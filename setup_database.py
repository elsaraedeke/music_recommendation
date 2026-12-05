"""Set up the database without overwriting existing data."""
import argparse
import csv
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql

from db import get_connection
from queries.recommend import METHOD_VERSIONS

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data" / "cleaned_data"
FEATURES = ("danceability", "energy", "loudness", "speechiness", "acousticness",
            "instrumentalness", "liveness", "valence", "tempo", "key", "mode")
CATALOG = {
    "artists": ("artist_id", "artist_name"),
    "genres": ("genre_id", "genre_name"),
    "albums": ("album_id", "album_name", "release_date", "artist_id"),
    "songs": ("track_id", "track_name", "artist_id", "track_popularity", "album_id", "genre_id", "subgenre", "duration_ms"),
    "song_genres": ("track_id", "genre_id"),
}
PRIMARY_KEYS = {
    "artists": ("artist_id",), "genres": ("genre_id",), "albums": ("album_id",),
    "songs": ("track_id",), "song_genres": ("track_id", "genre_id"), "users": ("user_id",),
    "history": ("history_id",), "track_likes": ("user_id", "track_id"),
    "generation_batches": ("batch_id",), "recommendation_runs": ("run_id",),
    "recommendation_items": ("run_id", "track_id"),
    "song_features": ("track_id",), "lastfm_accounts": ("lastfm_username",),
}
# Neon uses shorter varchar columns, so only the base type is checked here.
REQUIRED_COLUMNS = {
    "artists": {"artist_id": "integer", "artist_name": "text"},
    "genres": {"genre_id": "integer", "genre_name": "character varying"},
    "albums": {"album_id": "character varying", "album_name": "text", "release_date": "character varying", "artist_id": "integer"},
    "songs": {"track_id": "character varying", "track_name": "character varying", "artist_id": "integer", "track_popularity": "integer", "album_id": "character varying", "genre_id": "integer", "subgenre": "text", "duration_ms": "integer"},
    "song_genres": {"track_id": "character varying", "genre_id": "integer"},
    "song_features": {"track_id": "character varying", **dict.fromkeys(FEATURES, "double precision"),
                      "key": "integer", "mode": "integer"},
    "lastfm_accounts": {"lastfm_username": "text", "user_id": "integer"},
    "users": {"user_id": "integer", "username": "character varying"},
    "history": {"user_id": "integer", "track_id": "character varying", "played_when": "timestamp with time zone", "history_id": "bigint", "listened_ms": "integer", "source": "text"},
    "track_likes": {"user_id": "integer", "track_id": "character varying", "liked_when": "timestamp with time zone"},
    "generation_batches": {"batch_id": "text", "generated_at": "timestamp with time zone", "likes_count": "integer"},
    "recommendation_runs": {"run_id": "bigint", "user_id": "integer", "method": "text", "generated_at": "timestamp with time zone", "history_cutoff": "timestamp with time zone", "requested_k": "integer"},
    "recommendation_items": {"run_id": "bigint", "track_id": "character varying", "rank": "integer", "score": "numeric"},
}
FOREIGN_KEYS = {
    ("song_features", ("track_id",), "songs", ("track_id",)),
    ("lastfm_accounts", ("user_id",), "users", ("user_id",)),
    ("albums", ("artist_id",), "artists", ("artist_id",)),
    ("songs", ("artist_id",), "artists", ("artist_id",)),
    ("songs", ("album_id",), "albums", ("album_id",)),
    ("songs", ("genre_id",), "genres", ("genre_id",)),
    ("song_genres", ("track_id",), "songs", ("track_id",)),
    ("song_genres", ("genre_id",), "genres", ("genre_id",)),
    ("history", ("user_id",), "users", ("user_id",)),
    ("history", ("track_id",), "songs", ("track_id",)),
    ("track_likes", ("user_id",), "users", ("user_id",)),
    ("track_likes", ("track_id",), "songs", ("track_id",)),
    ("recommendation_runs", ("user_id",), "users", ("user_id",)),
    ("recommendation_items", ("run_id",), "recommendation_runs", ("run_id",)),
    ("recommendation_items", ("track_id",), "songs", ("track_id",)),
}


def validate_schema(conn):
    """Check that existing tables support the application."""
    columns = conn.execute("""SELECT table_name, column_name, data_type, is_nullable, is_identity
        FROM information_schema.columns WHERE table_schema = 'public'""").fetchall()
    found = {(table, column): (kind, nullable, identity) for table, column, kind, nullable, identity in columns}
    for table, spec in REQUIRED_COLUMNS.items():
        for column, kind in spec.items():
            actual = found.get((table, column))
            nullable = "YES" if (table, column) == ("history", "listened_ms") else "NO"
            if actual is None or actual[0] != kind or actual[1] != nullable:
                raise ValueError(f"Incompatible schema: {table}.{column}. Follow 'Update an existing database' in README.md.")
    for table, column in [("history", "history_id"), ("recommendation_runs", "run_id")]:
        if found[table, column][2] != "YES":
            raise ValueError(f"Incompatible schema: {table}.{column} must be an identity column.")
    constraints = conn.execute("""SELECT t.relname, c.contype,
        ARRAY(SELECT a.attname FROM unnest(c.conkey) WITH ORDINALITY k(num, ord)
              JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.num ORDER BY k.ord),
        p.relname,
        ARRAY(SELECT a.attname FROM unnest(c.confkey) WITH ORDINALITY k(num, ord)
              JOIN pg_attribute a ON a.attrelid = c.confrelid AND a.attnum = k.num ORDER BY k.ord),
        c.convalidated
        FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        LEFT JOIN pg_class p ON p.oid = c.confrelid
        WHERE n.nspname = 'public'""").fetchall()
    keys = {(t, kind, tuple(cols)) for t, kind, cols, _, _, valid in constraints if valid}
    for table, key in PRIMARY_KEYS.items():
        if (table, "p", key) not in keys:
            raise ValueError(f"Incompatible schema: missing primary key on {table}{key}.")
    if ("recommendation_items", "u", ("run_id", "rank")) not in keys:
        raise ValueError("Incompatible schema: recommendation ranks must be unique per run.")
    if ("lastfm_accounts", "u", ("user_id",)) not in keys:
        raise ValueError("Incompatible schema: each Last.fm account must have its own user.")
    foreign = {(t, tuple(cols), p, tuple(parent_cols)) for t, kind, cols, p, parent_cols, valid in constraints if kind == "f" and valid}
    if not FOREIGN_KEYS <= foreign:
        raise ValueError(f"Incompatible schema: missing foreign keys: {sorted(FOREIGN_KEYS - foreign)}")
    for table, minimum in {"albums": 1, "songs": 2, "history": 3, "song_features": 11, "lastfm_accounts": 1, "generation_batches": 1,
                           "recommendation_runs": 2, "recommendation_items": 2}.items():
        if sum(t == table and kind == "c" and valid for t, kind, _, _, _, valid in constraints) < minimum:
            raise ValueError(f"Incompatible schema: missing validated CHECK constraints on {table}.")
    method_checks = conn.execute("""SELECT pg_get_expr(c.conbin, c.conrelid),
        c.convalidated, c.conkey = ARRAY[a.attnum]
        FROM pg_constraint c JOIN pg_attribute a ON a.attrelid = c.conrelid
        AND a.attname = 'method' AND a.attnum = ANY(c.conkey)
        WHERE c.conrelid = 'public.recommendation_runs'::regclass AND c.contype = 'c'""").fetchall()
    upgrade_message = ("Incompatible recommendation method constraint. "
                       "Follow 'Update an existing database' in README.md.")
    if not any(valid for _, valid, _ in method_checks) or not all(single for _, _, single in method_checks):
        raise ValueError(upgrade_message)
    # Evaluate the checks without inserting rows or advancing identity sequences.
    # NOT VALID checks still apply to new rows. NULL passes a PostgreSQL CHECK.
    checks = sql.SQL(" AND ").join(
        sql.SQL("({}) IS NOT FALSE").format(sql.SQL(expression)) for expression, _, _ in method_checks)
    methods = [*METHOD_VERSIONS.values(), "genre_v1", "genre_v2", "audio_v2", "audio_v3", "__unsupported__"]
    accepted = conn.execute(sql.SQL("SELECT method, {} FROM unnest({}::text[]) AS candidates(method)").format(
        checks, sql.Literal(methods))).fetchall()
    if any(allowed != (method != "__unsupported__") for method, allowed in accepted):
        raise ValueError(upgrade_message)


def feature_value(value, column):
    if column not in ("key", "mode"):
        return float(value)
    try:
        number = Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"Audio feature {column} must contain integers.") from None
    if not number.is_finite() or number != number.to_integral_value():
        raise ValueError(f"Audio feature {column} must contain integers.")
    return int(number)


def upgrade_audio_metadata(conn, data_dir):
    """Fill missing key and mode values without changing existing audio features."""
    conn.execute("""ALTER TABLE public.song_features
        ADD COLUMN IF NOT EXISTS key integer,
        ADD COLUMN IF NOT EXISTS mode integer""")
    missing = {track: (key, mode) for track, key, mode in conn.execute(
        "SELECT track_id,key,mode FROM public.song_features WHERE key IS NULL OR mode IS NULL")}
    if missing:
        records = {}
        with (Path(data_dir) / "spotify_cleaned.csv").open(newline="", encoding="utf-8") as stream:
            reader = csv.DictReader(stream)
            if not {"track_id", "key", "mode"} <= set(reader.fieldnames or []):
                raise ValueError("spotify_cleaned.csv must include track_id, key, and mode for the audio update.")
            for row in reader:
                track = row["track_id"]
                if track in missing and track not in records:
                    records[track] = tuple(existing if existing is not None else feature_value(row[column], column)
                                           for column, existing in zip(("key", "mode"), missing[track]))
        if missing.keys() - records.keys():
            raise ValueError("Missing key or mode metadata for existing songs. Update spotify_cleaned.csv before upgrading.")
        conn.execute("""UPDATE public.song_features f
            SET key=COALESCE(f.key,source.key), mode=COALESCE(f.mode,source.mode)
            FROM unnest(%s::text[],%s::integer[],%s::integer[]) AS source(track_id,key,mode)
            WHERE f.track_id=source.track_id""",
            (list(records), [values[0] for values in records.values()], [values[1] for values in records.values()]))
    conn.execute("""ALTER TABLE public.song_features
        ALTER COLUMN key SET NOT NULL,
        ALTER COLUMN mode SET NOT NULL,
        DROP CONSTRAINT IF EXISTS song_features_key_check,
        DROP CONSTRAINT IF EXISTS song_features_mode_check,
        ADD CONSTRAINT song_features_key_check CHECK (key BETWEEN 0 AND 11),
        ADD CONSTRAINT song_features_mode_check CHECK (mode IN (0, 1))""")


def initialize_schema(conn, *, upgrade=False, data_dir=DATA_DIR):
    """Apply and validate the schema in one transaction."""
    with conn.transaction():
        if upgrade:
            if conn.execute("SELECT to_regclass('public.history')").fetchone()[0]:
                conn.execute("""ALTER TABLE public.history
                    ADD COLUMN IF NOT EXISTS source text NOT NULL DEFAULT 'local';
                    ALTER TABLE public.history ALTER COLUMN listened_ms DROP NOT NULL;
                    ALTER TABLE public.history DROP CONSTRAINT IF EXISTS history_source_check;
                    ALTER TABLE public.history ADD CONSTRAINT history_source_check
                        CHECK (source IN ('local', 'lastfm'));
                    ALTER TABLE public.history DROP CONSTRAINT IF EXISTS history_duration_known;
                    ALTER TABLE public.history ADD CONSTRAINT history_duration_known
                        CHECK (source = 'lastfm' OR listened_ms IS NOT NULL);""", prepare=False)
            if conn.execute("SELECT to_regclass('public.recommendation_runs')").fetchone()[0]:
                conn.execute("""ALTER TABLE public.recommendation_runs
                    DROP CONSTRAINT IF EXISTS recommendation_runs_method_check;
                    ALTER TABLE public.recommendation_runs ADD CONSTRAINT recommendation_runs_method_check
                        CHECK (method IN ('popularity_v1', 'genre_v1', 'genre_v2', 'genre_v3', 'audio_v1', 'audio_v2', 'audio_v3'));""", prepare=False)
            if conn.execute("SELECT to_regclass('public.song_features')").fetchone()[0]:
                upgrade_audio_metadata(conn, data_dir)
        elif conn.execute("SELECT to_regclass('public.history')").fetchone()[0]:
            if not conn.execute("""SELECT 1 FROM information_schema.columns
                WHERE table_schema='public' AND table_name='history' AND column_name='source'""").fetchone():
                raise ValueError("Database update required. Follow 'Update an existing database' in README.md.")
        conn.execute((BASE_DIR / "database" / "schema.sql").read_text(), prepare=False)
        validate_schema(conn)


def import_features(conn, data_dir, *, missing_only=False):
    """Use the same first source row per song as the catalog normalizer."""
    missing = None
    if missing_only:
        missing = {row[0] for row in conn.execute("""SELECT s.track_id FROM public.songs s
            LEFT JOIN public.song_features f USING(track_id) WHERE f.track_id IS NULL""")}
        if not missing:
            return 0
    with (Path(data_dir) / "spotify_cleaned.csv").open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        if not {"track_id", *FEATURES} <= set(reader.fieldnames or []):
            raise ValueError("spotify_cleaned.csv is missing audio features. Rerun data cleaning.")
        seen, records = set(), []
        for row in reader:
            if missing is not None and row["track_id"] not in missing:
                continue
            if row["track_id"] not in seen:
                records.append((row["track_id"], *(feature_value(row[column], column) for column in FEATURES)))
                seen.add(row["track_id"])
    if not records:
        if missing_only:
            return 0
        raise ValueError("No audio features found in spotify_cleaned.csv.")
    stage = sql.Identifier(f"audio_{uuid4().hex}")
    conn.execute(sql.SQL("CREATE TEMP TABLE {} (LIKE public.song_features INCLUDING ALL) ON COMMIT DROP").format(stage))
    columns = sql.SQL(", ").join(map(sql.Identifier, ("track_id", *FEATURES)))
    with conn.cursor() as cur:
        with cur.copy(sql.SQL("COPY {} ({}) FROM STDIN").format(stage, columns)) as copy:
            for row in records:
                copy.write_row(row)
    differences = sql.SQL(" OR ").join(sql.SQL("t.{} IS DISTINCT FROM s.{}").format(
        sql.Identifier(column), sql.Identifier(column)) for column in FEATURES)
    if conn.execute(sql.SQL("""SELECT EXISTS (SELECT 1 FROM public.song_features t
        JOIN {} s USING(track_id) WHERE {})""").format(stage, differences)).fetchone()[0]:
        raise ValueError("Conflicting audio features. No imported rows were committed.")
    return conn.execute(sql.SQL("INSERT INTO public.song_features ({}) SELECT {} FROM {} ON CONFLICT DO NOTHING").format(
        columns, columns, stage)).rowcount


def import_catalog(conn, data_dir=DATA_DIR):
    """Stage and validate all CSVs before importing. Conflicts roll back the import.

    Table locks prevent concurrent catalog edits during validation and loading.
    """
    data_dir = Path(data_dir)
    added = {}
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(341, 101)")
        conn.execute(sql.SQL("LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE").format(
            sql.SQL(", ").join(sql.Identifier("public", table) for table in [*CATALOG, "song_features"])))
        staged = {}
        for table, columns in CATALOG.items():
            source = data_dir / f"{table}.csv"
            with source.open(newline="", encoding="utf-8") as stream:
                header = next(csv.reader(stream), None)
            if header != list(columns):
                raise ValueError(f"Unexpected columns in {source.name}: expected {list(columns)}. Rerun normalization.")
            stage = f"catalog_{table}_{uuid4().hex}"
            staged[table] = stage
            conn.execute(sql.SQL("CREATE TEMP TABLE {} (LIKE {} INCLUDING ALL) ON COMMIT DROP").format(
                sql.Identifier(stage), sql.Identifier("public", table)))
            with source.open("rb") as stream, conn.cursor() as cur:
                with cur.copy(sql.SQL("COPY {} ({}) FROM STDIN WITH (FORMAT CSV, HEADER true)").format(
                    sql.Identifier(stage), sql.SQL(", ").join(map(sql.Identifier, columns)))) as copy:
                    while chunk := stream.read(65536):
                        copy.write(chunk)
            if not conn.execute(sql.SQL("SELECT EXISTS (SELECT 1 FROM {})").format(sql.Identifier(stage))).fetchone()[0]:
                raise ValueError(f"Empty catalog source: {source.name}")
            match = sql.SQL(" AND ").join(
                sql.SQL("t.{} = s.{}").format(sql.Identifier(key), sql.Identifier(key)) for key in PRIMARY_KEYS[table])
            values = [column for column in columns if column not in PRIMARY_KEYS[table]]
            if values:
                different = sql.SQL(" OR ").join(
                    sql.SQL("t.{} IS DISTINCT FROM s.{}").format(sql.Identifier(column), sql.Identifier(column)) for column in values)
                conflict = conn.execute(sql.SQL("SELECT EXISTS (SELECT 1 FROM {} t JOIN {} s ON {} WHERE {})").format(
                    sql.Identifier("public", table), sql.Identifier(stage), match, different)).fetchone()[0]
                if conflict:
                    raise ValueError(f"Conflicting catalog data in {table}. No imported rows were committed. Use a fresh database or an explicit migration.")
        # Foreign keys don't guarantee that every song has its primary genre link.
        missing_primary = conn.execute(sql.SQL("""SELECT EXISTS (
            SELECT 1 FROM {} s
            LEFT JOIN {} sg ON sg.track_id = s.track_id AND sg.genre_id = s.genre_id
            WHERE sg.track_id IS NULL
        )""").format(sql.Identifier(staged["songs"]), sql.Identifier(staged["song_genres"]))).fetchone()[0]
        if missing_primary:
            raise ValueError("Incomplete song_genres.csv: every song must include its primary genre association.")
        for table, columns in CATALOG.items():
            column_sql = sql.SQL(", ").join(map(sql.Identifier, columns))
            result = conn.execute(sql.SQL("INSERT INTO {} ({}) SELECT {} FROM {} ON CONFLICT ({}) DO NOTHING").format(
                sql.Identifier("public", table), column_sql, column_sql, sql.Identifier(staged[table]),
                sql.SQL(", ").join(map(sql.Identifier, PRIMARY_KEYS[table]))))
            added[table] = result.rowcount
        added["song_features"] = import_features(conn, data_dir)
    return added


def upgrade_database(conn, data_dir=DATA_DIR):
    """Update tables and add missing audio features without reloading the catalog."""
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(341, 101)")
        initialize_schema(conn, upgrade=True, data_dir=data_dir)
        conn.execute("LOCK TABLE public.songs, public.song_features IN SHARE ROW EXCLUSIVE MODE")
        return {"song_features": import_features(conn, data_dir, missing_only=True)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", help="Database URL (default: DATABASE_URL/.env).")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--skip-seed", action="store_true", help="Load the catalog without demo users, plays, or likes.")
    parser.add_argument("--upgrade", action="store_true", help="Update tables and add missing audio features. Keeps existing catalog and listener data.")
    parser.add_argument("--role", help="Use this database role for setup, such as project_developers.")
    args = parser.parse_args()
    from pipeline.seed import seed
    connection = psycopg.connect(args.database_url, connect_timeout=15) if args.database_url else get_connection()
    with connection as conn:
        with conn.transaction():
            if args.role:
                conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(args.role)))
            if args.upgrade:
                counts = upgrade_database(conn, args.data_dir)
                seed_counts = {}
            else:
                initialize_schema(conn)
                counts = import_catalog(conn, args.data_dir)
                seed_counts = seed(conn) if not args.skip_seed else {}
    for table, count in counts.items():
        print(f"{table}: {count} new rows")
    for name, count in seed_counts.items():
        print(f"synthetic {name}: {count} new rows")
    print("Setup complete. Existing records were kept.")


if __name__ == "__main__":
    main()
