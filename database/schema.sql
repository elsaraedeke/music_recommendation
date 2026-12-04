-- PostgreSQL 16+. Creates missing tables and replaces duration triggers.
-- Existing table definitions stay unchanged. setup_database.py checks them.
-- Check first so an existing schema does not require database CREATE permission.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_namespace WHERE nspname = 'public') THEN
        CREATE SCHEMA public;
    END IF;
END;
$$;

CREATE TABLE IF NOT EXISTS public.artists (
    artist_id integer PRIMARY KEY,
    artist_name text NOT NULL
);
CREATE TABLE IF NOT EXISTS public.genres (
    genre_id integer PRIMARY KEY,
    genre_name varchar(100) NOT NULL
);
CREATE TABLE IF NOT EXISTS public.albums (
    album_id varchar(22) PRIMARY KEY,
    album_name text NOT NULL,
    release_date varchar(10) NOT NULL,
    artist_id integer NOT NULL REFERENCES public.artists(artist_id),
    CONSTRAINT valid_release_date_format CHECK (release_date ~ '^[0-9]{4}(-[0-9]{2}(-[0-9]{2})?)?$')
);
CREATE TABLE IF NOT EXISTS public.songs (
    track_id varchar(300) PRIMARY KEY,
    track_name varchar(300) NOT NULL,
    artist_id integer NOT NULL REFERENCES public.artists(artist_id),
    track_popularity integer NOT NULL CHECK (track_popularity BETWEEN 0 AND 100),
    album_id varchar(300) NOT NULL REFERENCES public.albums(album_id),
    genre_id integer NOT NULL REFERENCES public.genres(genre_id),
    subgenre text NOT NULL,
    duration_ms integer NOT NULL CHECK (duration_ms > 0)
);
CREATE TABLE IF NOT EXISTS public.song_genres (
    track_id varchar NOT NULL REFERENCES public.songs(track_id),
    genre_id integer NOT NULL REFERENCES public.genres(genre_id),
    PRIMARY KEY (track_id, genre_id)
);
CREATE TABLE IF NOT EXISTS public.song_features (
    track_id varchar(300) PRIMARY KEY REFERENCES public.songs(track_id),
    danceability double precision NOT NULL CHECK (danceability BETWEEN 0 AND 1),
    energy double precision NOT NULL CHECK (energy BETWEEN 0 AND 1),
    loudness double precision NOT NULL CHECK (loudness BETWEEN -60 AND 5),
    speechiness double precision NOT NULL CHECK (speechiness BETWEEN 0 AND 1),
    acousticness double precision NOT NULL CHECK (acousticness BETWEEN 0 AND 1),
    instrumentalness double precision NOT NULL CHECK (instrumentalness BETWEEN 0 AND 1),
    liveness double precision NOT NULL CHECK (liveness BETWEEN 0 AND 1),
    valence double precision NOT NULL CHECK (valence BETWEEN 0 AND 1),
    tempo double precision NOT NULL CHECK (tempo BETWEEN 0 AND 300)
);
CREATE TABLE IF NOT EXISTS public.users (
    user_id integer PRIMARY KEY,
    username varchar(100) NOT NULL
);
CREATE TABLE IF NOT EXISTS public.lastfm_accounts (
    lastfm_username text PRIMARY KEY CHECK (lastfm_username = lower(lastfm_username)
        AND length(lastfm_username) BETWEEN 1 AND 100),
    user_id integer UNIQUE NOT NULL REFERENCES public.users(user_id)
);
CREATE TABLE IF NOT EXISTS public.history (
    user_id integer NOT NULL REFERENCES public.users(user_id),
    track_id varchar(50) NOT NULL REFERENCES public.songs(track_id),
    played_when timestamptz NOT NULL,
    history_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    listened_ms integer CHECK (listened_ms >= 0),
    source text NOT NULL DEFAULT 'local' CHECK (source IN ('local', 'lastfm')),
    CONSTRAINT history_duration_known CHECK (source = 'lastfm' OR listened_ms IS NOT NULL)
);
CREATE UNIQUE INDEX IF NOT EXISTS history_lastfm_event_key
    ON public.history (user_id, track_id, played_when) WHERE source = 'lastfm';
CREATE TABLE IF NOT EXISTS public.track_likes (
    user_id integer NOT NULL REFERENCES public.users(user_id),
    track_id varchar(50) NOT NULL REFERENCES public.songs(track_id),
    liked_when timestamptz NOT NULL,
    PRIMARY KEY (user_id, track_id)
);
CREATE TABLE IF NOT EXISTS public.generation_batches (
    batch_id text PRIMARY KEY,
    generated_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    likes_count integer NOT NULL CHECK (likes_count >= 0)
);
CREATE TABLE IF NOT EXISTS public.recommendation_runs (
    run_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id integer NOT NULL REFERENCES public.users(user_id),
    method text NOT NULL CHECK (method IN ('popularity_v1', 'genre_v1', 'genre_v2', 'genre_v3', 'audio_v1')),
    generated_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    history_cutoff timestamptz NOT NULL,
    requested_k integer NOT NULL CHECK (requested_k > 0)
);
CREATE TABLE IF NOT EXISTS public.recommendation_items (
    run_id bigint NOT NULL REFERENCES public.recommendation_runs(run_id) ON DELETE CASCADE,
    track_id varchar(300) NOT NULL REFERENCES public.songs(track_id),
    rank integer NOT NULL CHECK (rank > 0),
    score numeric NOT NULL CHECK (score >= 0),
    PRIMARY KEY (run_id, track_id),
    UNIQUE (run_id, rank)
);

-- Original staging table. Current setup imports the cleaned CSVs directly.
CREATE TABLE IF NOT EXISTS public.spotify_raw (
    track_id text, track_name text, track_artist text, track_popularity text,
    track_album_id text, track_album_name text, track_album_release_date text,
    playlist_name text, playlist_id text, playlist_genre text, playlist_subgenre text,
    danceability text, energy text, key text, loudness text, mode text,
    speechiness text, acousticness text, instrumentalness text, liveness text,
    valence text, tempo text, duration_ms text, release_date_precision text
);

CREATE OR REPLACE FUNCTION public.check_listen_duration() RETURNS trigger
LANGUAGE plpgsql VOLATILE AS $$
DECLARE
    song_duration integer;
BEGIN
    -- Prevent the song from being shortened while this listen is checked.
    SELECT duration_ms INTO song_duration FROM public.songs
    WHERE track_id = NEW.track_id FOR SHARE;
    IF NEW.listened_ms > song_duration THEN
        RAISE EXCEPTION 'Listening time exceeds song duration' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE OR REPLACE TRIGGER check_listen_duration
BEFORE INSERT OR UPDATE OF track_id, listened_ms ON public.history
FOR EACH ROW EXECUTE FUNCTION public.check_listen_duration();

CREATE OR REPLACE FUNCTION public.check_song_duration() RETURNS trigger
LANGUAGE plpgsql VOLATILE AS $$
BEGIN
    -- A fixed transaction snapshot could miss a recently committed listen.
    IF current_setting('transaction_isolation') NOT IN ('read committed', 'read uncommitted') THEN
        RAISE EXCEPTION 'Song-duration decreases require READ COMMITTED isolation'
            USING ERRCODE = '0A000', HINT = 'Retry the duration update in a READ COMMITTED transaction.';
    END IF;
    -- UPDATE holds the song lock until this transaction ends.
    IF EXISTS (SELECT 1 FROM public.history
               WHERE track_id = OLD.track_id AND listened_ms > NEW.duration_ms) THEN
        RAISE EXCEPTION 'Song duration cannot be shorter than an existing listen'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE OR REPLACE TRIGGER check_song_duration
BEFORE UPDATE OF duration_ms ON public.songs
FOR EACH ROW WHEN (NEW.duration_ms < OLD.duration_ms)
EXECUTE FUNCTION public.check_song_duration();
