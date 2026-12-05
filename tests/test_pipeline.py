"""Pipeline tests use an empty localhost *_test database and roll back all changes."""

import csv
import io
import os
import tempfile
import unittest
from contextlib import nullcontext, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pandas as pd
import psycopg
from psycopg.conninfo import conninfo_to_dict


def cleaned_fixture(directory):
    from setup_database import FEATURES
    columns = ["track_id", "track_name", "track_artist", "track_popularity",
               "track_album_id", "track_album_name", "track_album_release_date",
               "playlist_genre", "playlist_subgenre", "duration_ms"]
    rows = [
        ("track_a", "Song A", "Artist A", 80, "album_a", "Album A", "2020", "pop", "pop subgenre", 60000),
        ("track_a", "Song A", "Artist A", 80, "album_a", "Album A", "2020", "rock", "rock subgenre", 60000),
        ("track_b", "Song B", "Artist A", 60, "album_a", "Album A", "2020", "pop", "pop subgenre", 120000),
        ("track_b", "Song B", "Artist A", 60, "album_a", "Album A", "2020", "pop", "pop subgenre", 120000),
        ("track_c", "Song C", "Artist B", 40, "album_b", "Album B", "2021-02", "rock", "rock subgenre", 240000),
        ("track_d", "Song D", "Artist A", 20, "album_a", "Album A", "2020", "pop", "pop subgenre", 180000),
    ]
    with (Path(directory) / "spotify_cleaned.csv").open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([*columns, *FEATURES])
        writer.writerows([(*row, .5, .6, -12, .1, .2, .1, .2, .7, 120, 5, 1) for row in rows])


def prepare_csvs(directory):
    from pipeline.normalize_catalog import normalize
    cleaned_fixture(directory)
    return normalize(Path(directory))


class NormalizationTests(unittest.TestCase):
    def test_duration_all_genres_and_primary_genre_are_exported(self):
        with tempfile.TemporaryDirectory() as directory:
            counts = prepare_csvs(directory)
            songs = pd.read_csv(Path(directory, "songs.csv")).set_index("track_id")
            pairs = pd.read_csv(Path(directory, "song_genres.csv"))
            self.assertEqual(counts["songs"], 4)
            self.assertEqual(counts["song_genres"], 5)
            self.assertEqual(songs.loc["track_a", "duration_ms"], 60000)
            self.assertEqual(songs.loc["track_c", "duration_ms"], 240000)
            self.assertEqual(songs.loc["track_a", "genre_id"], 1)
            self.assertEqual(songs.loc["track_a", "subgenre"], "pop subgenre")
            self.assertEqual(set(map(tuple, pairs.values)), {
                ("track_a", 1), ("track_a", 2), ("track_b", 1), ("track_c", 2), ("track_d", 1)})

    def test_repeated_normalization_is_byte_identical(self):
        from pipeline.normalize_catalog import normalize
        with tempfile.TemporaryDirectory() as directory:
            prepare_csvs(directory)
            outputs = [path for path in Path(directory).glob("*.csv") if path.name != "spotify_cleaned.csv"]
            first = {path.name: path.read_bytes() for path in outputs}
            normalize(Path(directory))
            self.assertEqual(first, {path.name: path.read_bytes() for path in outputs})

    def test_invalid_duration_preserves_previous_outputs(self):
        from pipeline.normalize_catalog import normalize
        with tempfile.TemporaryDirectory() as directory:
            prepare_csvs(directory)
            source = Path(directory, "spotify_cleaned.csv")
            outputs = [path for path in Path(directory).glob("*.csv") if path != source]
            before = {path.name: path.read_bytes() for path in outputs}
            invalid = pd.read_csv(source)
            invalid.loc[invalid["track_id"] == "track_a", "duration_ms"] = 0
            invalid.to_csv(source, index=False)
            with self.assertRaises(ValueError):
                normalize(Path(directory))
            self.assertEqual(before, {path.name: path.read_bytes() for path in outputs})


class PipelineDatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.database_url = os.environ.get("TEST_DATABASE_URL")
        if not cls.database_url:
            raise unittest.SkipTest("Set TEST_DATABASE_URL to an empty localhost database ending in _test.")
        info = conninfo_to_dict(cls.database_url)
        if info.get("host") not in {"localhost", "127.0.0.1", "::1"} or not info.get("dbname", "").endswith("_test"):
            raise RuntimeError("Pipeline tests require an explicit localhost *_test database.")
        if any(key in info for key in ("hostaddr", "service")) or any(os.environ.get(key) for key in ("PGHOSTADDR", "PGSERVICE")):
            raise RuntimeError("Do not use hostaddr/service overrides for pipeline tests.")
        with psycopg.connect(cls.database_url, connect_timeout=10) as conn:
            if conn.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'").fetchall():
                raise RuntimeError("Use an empty test database. Existing tables will never be dropped.")

    def setUp(self):
        self.conn = psycopg.connect(self.database_url, connect_timeout=10)
        self.addCleanup(self.conn.close)
        self.addCleanup(self.conn.rollback)
        self.conn.execute("BEGIN")
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.data_dir = Path(self.directory.name)
        prepare_csvs(self.data_dir)

    def load_catalog(self):
        from setup_database import import_catalog, initialize_schema
        initialize_schema(self.conn)
        return import_catalog(self.conn, self.data_dir)

    def load_listener(self):
        self.load_catalog()
        self.conn.execute("INSERT INTO public.users VALUES (1, 'listener')")

    def test_setup_and_upgrade_without_database_create_permission(self):
        from psycopg import sql
        from setup_database import import_catalog, initialize_schema
        if not self.conn.execute("SELECT rolsuper FROM pg_roles WHERE rolname=current_user").fetchone()[0]:
            self.skipTest("The permission regression needs a local superuser to create a temporary role.")
        role = sql.Identifier(f"setup_test_{uuid4().hex}")
        self.conn.execute(sql.SQL("CREATE ROLE {} NOLOGIN NOINHERIT").format(role))
        self.conn.execute(sql.SQL("GRANT USAGE, CREATE ON SCHEMA public TO {}").format(role))
        self.conn.execute(sql.SQL("SET LOCAL ROLE {}").format(role))
        self.assertFalse(self.conn.execute(
            "SELECT has_database_privilege(current_user,current_database(),'CREATE')").fetchone()[0])
        # Reproduce the original failure even though public already exists.
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            with self.conn.transaction():
                self.conn.execute("CREATE SCHEMA IF NOT EXISTS public")
        initialize_schema(self.conn)
        self.assertEqual(import_catalog(self.conn, self.data_dir)["songs"], 4)
        self.conn.execute("INSERT INTO public.users VALUES (1,'listener')")
        self.listen()
        self.conn.execute("ALTER TABLE public.history DROP COLUMN source")
        self.conn.execute("ALTER TABLE public.history ALTER COLUMN listened_ms SET NOT NULL")
        initialize_schema(self.conn, upgrade=True)
        self.assertTrue(all(count == 0 for count in import_catalog(self.conn, self.data_dir).values()))
        self.assertEqual(self.conn.execute("SELECT listened_ms,source FROM public.history").fetchall(), [(30000, 'local')])

    def listen(self, track="track_a", listened=30000, user=1):
        return self.conn.execute("""INSERT INTO public.history
            (user_id,track_id,played_when,listened_ms)
            VALUES (%s,%s,'2026-08-01T12:00:00Z',%s) RETURNING history_id""",
            (user, track, listened)).fetchone()[0]

    def test_schema_rejects_old_and_permissive_method_checks(self):
        from setup_database import initialize_schema, validate_schema
        self.load_catalog()
        for expression in (
            "method IN ('popularity_v1', 'genre_v1')",
            "method <> 'genre_v2'",
            "method IS NOT NULL",
            "CASE WHEN method = 'genre_v2' THEN true ELSE NULL END",
        ):
            with self.subTest(expression=expression):
                self.conn.execute("ALTER TABLE public.recommendation_runs DROP CONSTRAINT recommendation_runs_method_check")
                self.conn.execute(f"ALTER TABLE public.recommendation_runs ADD CONSTRAINT recommendation_runs_method_check CHECK ({expression})")
                with self.assertRaisesRegex(ValueError, "README.md"):
                    initialize_schema(self.conn)
                self.assertEqual(self.conn.execute("SELECT count(*) FROM public.songs").fetchone()[0], 4)
        self.conn.execute("ALTER TABLE public.recommendation_runs DROP CONSTRAINT recommendation_runs_method_check")
        self.conn.execute("ALTER TABLE public.recommendation_runs ADD CHECK (requested_k < 1000)")
        with self.assertRaisesRegex(ValueError, "README.md"):
            validate_schema(self.conn)

    def test_schema_accepts_equivalent_method_check_without_changing_rows_or_sequence(self):
        from setup_database import validate_schema
        self.load_listener()
        self.conn.execute("""INSERT INTO public.recommendation_runs (user_id,method,history_cutoff,requested_k)
            VALUES (1,'genre_v1','2026-09-01T00:00:00Z',10)""")
        self.conn.execute("ALTER TABLE public.recommendation_runs DROP CONSTRAINT recommendation_runs_method_check")
        self.conn.execute("""ALTER TABLE public.recommendation_runs ADD CONSTRAINT supported_methods
            CHECK (method='genre_v2' OR method='popularity_v1' OR method='genre_v1'
                OR method='genre_v3' OR method='audio_v1' OR method='audio_v2' OR method='audio_v3')""")
        self.conn.execute("""ALTER TABLE public.recommendation_runs ADD CONSTRAINT method_family
            CHECK (method LIKE 'genre_v%' OR method='popularity_v1' OR method IN ('audio_v1','audio_v2','audio_v3'))""")
        rows = self.conn.execute("SELECT * FROM public.recommendation_runs").fetchall()
        sequence = self.conn.execute("SELECT last_value,is_called FROM public.recommendation_runs_run_id_seq").fetchone()
        validate_schema(self.conn)
        self.assertEqual(self.conn.execute("SELECT * FROM public.recommendation_runs").fetchall(), rows)
        self.assertEqual(self.conn.execute("SELECT last_value,is_called FROM public.recommendation_runs_run_id_seq").fetchone(), sequence)

    def test_schema_rejects_conflicting_additional_method_checks(self):
        from setup_database import validate_schema
        self.load_catalog()
        for expression, validity in (("method <> 'genre_v2'", ""), ("method <> 'genre_v2'", "NOT VALID"),
                                     ("method <> 'genre_v2' OR requested_k=1", "")):
            with self.subTest(expression=expression, validity=validity):
                self.conn.execute(f"ALTER TABLE public.recommendation_runs ADD CONSTRAINT extra_method_check CHECK ({expression}) {validity}")
                with self.assertRaisesRegex(ValueError, "README.md"):
                    validate_schema(self.conn)
                self.conn.execute("ALTER TABLE public.recommendation_runs DROP CONSTRAINT extra_method_check")

    def test_upgrade_preserves_saved_lists_and_history_and_can_be_repeated(self):
        from setup_database import initialize_schema
        self.load_listener()
        self.listen()
        self.conn.execute("ALTER TABLE public.history DROP COLUMN source")
        self.conn.execute("ALTER TABLE public.history ALTER COLUMN listened_ms SET NOT NULL")
        self.conn.execute("ALTER TABLE public.recommendation_runs DROP CONSTRAINT recommendation_runs_method_check")
        self.conn.execute("""ALTER TABLE public.recommendation_runs ADD CONSTRAINT recommendation_runs_method_check
            CHECK (method IN ('popularity_v1','genre_v1'))""")
        run_id = self.conn.execute("""INSERT INTO public.recommendation_runs (user_id,method,history_cutoff,requested_k)
            VALUES (1,'genre_v1','2026-09-01T00:00:00Z',1) RETURNING run_id""").fetchone()[0]
        self.conn.execute("INSERT INTO public.recommendation_items VALUES (%s,'track_a',1,0.5)", (run_id,))
        with self.assertRaisesRegex(ValueError, "README.md"):
            initialize_schema(self.conn)
        for _ in range(2):
            initialize_schema(self.conn, upgrade=True)
        self.assertEqual(self.conn.execute("SELECT listened_ms,source FROM public.history").fetchall(), [(30000, "local")])
        self.assertEqual(self.conn.execute("SELECT run_id,method FROM public.recommendation_runs").fetchall(), [(run_id, "genre_v1")])
        self.assertEqual(self.conn.execute("SELECT run_id,track_id FROM public.recommendation_items").fetchall(), [(run_id, "track_a")])
        self.conn.execute("""INSERT INTO public.recommendation_runs (user_id,method,history_cutoff,requested_k)
            VALUES (1,'audio_v1','2026-09-01T00:00:00Z',1)""")

    def test_audio_upgrade_keeps_earlier_scores_and_accepts_new_runs(self):
        from queries.recommend import save_recommendations
        from setup_database import initialize_schema, validate_schema
        self.load_listener()
        self.conn.execute("ALTER TABLE public.recommendation_runs DROP CONSTRAINT recommendation_runs_method_check")
        self.conn.execute("""ALTER TABLE public.recommendation_runs ADD CONSTRAINT recommendation_runs_method_check
            CHECK (method IN ('popularity_v1','genre_v1','genre_v2','genre_v3','audio_v2','audio_v3'))""")
        old_runs = []
        for method, score in (("audio_v2", 2.75), ("audio_v3", 2.5)):
            run_id = self.conn.execute("""INSERT INTO public.recommendation_runs
                (user_id,method,history_cutoff,requested_k)
                VALUES (1,%s,'2026-09-01T00:00:00Z',1) RETURNING run_id""", (method,)).fetchone()[0]
            self.conn.execute("INSERT INTO public.recommendation_items VALUES (%s,'track_a',1,%s)", (run_id, score))
            old_runs.append((run_id, method, score))
        with self.assertRaisesRegex(ValueError, "README.md"):
            validate_schema(self.conn)
        for _ in range(2):
            initialize_schema(self.conn, upgrade=True)
        new_run = save_recommendations(self.conn, 1, "audio", datetime(2026, 9, 1, tzinfo=timezone.utc), 2)
        for run_id, method, score in old_runs:
            self.assertEqual(self.conn.execute("""SELECT r.method,i.track_id,i.rank,i.score
                FROM public.recommendation_runs r JOIN public.recommendation_items i USING(run_id)
                WHERE r.run_id=%s""", (run_id,)).fetchone(), (method, "track_a", 1, score))
        self.assertEqual(self.conn.execute("SELECT method FROM public.recommendation_runs WHERE run_id=%s", (new_run,)).fetchone()[0], "audio_v1")

    def test_unknown_duration_is_allowed_only_for_lastfm(self):
        self.load_listener()
        with self.assertRaises(psycopg.errors.CheckViolation):
            with self.conn.transaction():
                self.listen(listened=None)
        self.conn.execute("""INSERT INTO public.history(user_id,track_id,played_when,listened_ms,source)
            VALUES (1,'track_a',CURRENT_TIMESTAMP,NULL,'lastfm')""")
        self.assertIsNone(self.conn.execute("SELECT listened_ms FROM public.history").fetchone()[0])

    def test_upgrade_preserves_edits_and_adds_only_missing_matched_features(self):
        from setup_database import upgrade_database
        self.load_listener()
        self.listen()
        self.conn.execute("INSERT INTO public.track_likes VALUES (1,'track_a',CURRENT_TIMESTAMP)")
        self.conn.execute("UPDATE public.albums SET release_date='1999-12' WHERE album_id='album_a'")
        self.conn.execute("UPDATE public.songs SET track_name='Edited title' WHERE track_id='track_a'")
        self.conn.execute("UPDATE public.song_features SET energy=.95 WHERE track_id='track_a'")
        self.conn.execute("DELETE FROM public.song_features WHERE track_id IN ('track_b','track_c')")
        self.conn.execute("DELETE FROM public.song_genres WHERE track_id='track_c'")
        self.conn.execute("DELETE FROM public.songs WHERE track_id='track_c'")
        tables = ("artists", "albums", "genres", "songs", "song_genres", "users", "history", "track_likes")
        before = {table: self.conn.execute(f"SELECT * FROM public.{table} ORDER BY 1,2").fetchall()
                  for table in tables}
        source = self.data_dir / "spotify_cleaned.csv"
        data = pd.read_csv(source)
        data["energy"] = data["energy"].astype(object)
        data.loc[data.track_id.isin(['track_a', 'track_c']), 'energy'] = 'not a number'
        data.to_csv(source, index=False)

        self.assertEqual(upgrade_database(self.conn, self.data_dir), {"song_features": 1})
        self.assertEqual(upgrade_database(self.conn, self.data_dir), {"song_features": 0})
        self.assertEqual({table: self.conn.execute(f"SELECT * FROM public.{table} ORDER BY 1,2").fetchall()
                          for table in tables}, before)
        self.assertEqual(self.conn.execute("SELECT track_id,energy FROM public.song_features ORDER BY track_id").fetchall(),
                         [('track_a', .95), ('track_b', .6), ('track_d', .6)])

    def test_invalid_missing_features_roll_back_schema_upgrade(self):
        from setup_database import upgrade_database
        self.load_listener()
        self.listen()
        self.conn.execute("DELETE FROM public.song_features WHERE track_id='track_b'")
        self.conn.execute("ALTER TABLE public.history DROP COLUMN source")
        self.conn.execute("ALTER TABLE public.history ALTER COLUMN listened_ms SET NOT NULL")
        self.conn.execute("ALTER TABLE public.recommendation_runs DROP CONSTRAINT recommendation_runs_method_check")
        self.conn.execute("""ALTER TABLE public.recommendation_runs ADD CONSTRAINT recommendation_runs_method_check
            CHECK (method IN ('popularity_v1','genre_v1'))""")
        constraint = """SELECT pg_get_constraintdef(oid) FROM pg_constraint
            WHERE conrelid='public.recommendation_runs'::regclass AND conname='recommendation_runs_method_check'"""
        previous = self.conn.execute(constraint).fetchone()[0]
        source = self.data_dir / "spotify_cleaned.csv"
        data = pd.read_csv(source)
        data.loc[data.track_id == 'track_b', 'energy'] = 2
        data.to_csv(source, index=False)

        with self.assertRaises(psycopg.errors.CheckViolation):
            upgrade_database(self.conn, self.data_dir)
        self.assertIsNone(self.conn.execute("""SELECT 1 FROM information_schema.columns
            WHERE table_schema='public' AND table_name='history' AND column_name='source'""").fetchone())
        self.assertEqual(self.conn.execute("""SELECT is_nullable FROM information_schema.columns
            WHERE table_schema='public' AND table_name='history' AND column_name='listened_ms'""").fetchone()[0], 'NO')
        self.assertEqual(self.conn.execute(constraint).fetchone()[0], previous)
        self.assertEqual(self.conn.execute("SELECT listened_ms FROM public.history").fetchall(), [(30000,)])
        self.assertIsNone(self.conn.execute("SELECT 1 FROM public.song_features WHERE track_id='track_b'").fetchone())

    def test_upgrade_backfills_key_and_mode_without_overwriting_existing_features(self):
        from setup_database import initialize_schema
        self.load_catalog()
        self.conn.execute("UPDATE public.song_features SET energy=.95 WHERE track_id='track_a'")
        self.conn.execute("ALTER TABLE public.song_features DROP COLUMN key, DROP COLUMN mode")
        before = self.conn.execute("SELECT * FROM public.song_features ORDER BY track_id").fetchall()
        source = self.data_dir / "spotify_cleaned.csv"
        data = pd.read_csv(source)
        data.loc[data.track_id == 'track_a', ['key', 'mode']] = [11, 0]
        data.to_csv(source, index=False)
        for _ in range(2):
            initialize_schema(self.conn, upgrade=True, data_dir=self.data_dir)
        self.assertEqual([row[:-2] for row in self.conn.execute(
            "SELECT * FROM public.song_features ORDER BY track_id").fetchall()], before)
        self.assertEqual(self.conn.execute("SELECT track_id,key,mode FROM public.song_features ORDER BY track_id").fetchall(),
                         [('track_a', 11, 0), ('track_b', 5, 1), ('track_c', 5, 1), ('track_d', 5, 1)])

    def test_missing_key_and_mode_source_rolls_back_upgrade(self):
        from setup_database import initialize_schema
        self.load_catalog()
        self.conn.execute("ALTER TABLE public.song_features DROP COLUMN key, DROP COLUMN mode")
        before = self.conn.execute("SELECT * FROM public.song_features ORDER BY track_id").fetchall()
        source = self.data_dir / "spotify_cleaned.csv"
        data = pd.read_csv(source)
        data[data.track_id != 'track_a'].to_csv(source, index=False)
        with self.assertRaises(ValueError):
            initialize_schema(self.conn, upgrade=True, data_dir=self.data_dir)
        self.assertEqual(self.conn.execute("SELECT * FROM public.song_features ORDER BY track_id").fetchall(), before)
        self.assertEqual(self.conn.execute("""SELECT column_name FROM information_schema.columns
            WHERE table_schema='public' AND table_name='song_features' AND column_name IN ('key','mode')""").fetchall(), [])

    def test_upgrade_command_skips_catalog_files_and_demo_generation(self):
        import setup_database
        self.load_listener()
        self.listen()
        self.conn.execute("UPDATE public.albums SET album_name='Shared catalog edit' WHERE album_id='album_a'")
        self.conn.execute("DELETE FROM public.song_features WHERE track_id='track_b'")
        for table in setup_database.CATALOG:
            (self.data_dir / f"{table}.csv").unlink()
        output = io.StringIO()
        with patch('sys.argv', ['setup_database.py', '--upgrade', '--data-dir', str(self.data_dir)]), \
             patch.object(setup_database, 'get_connection', return_value=nullcontext(self.conn)), \
             patch('pipeline.seed.seed') as seed, redirect_stdout(output):
            setup_database.main()
            seed.assert_not_called()
        self.assertIn('song_features: 1 new rows', output.getvalue())
        self.assertEqual(self.conn.execute("SELECT album_name FROM public.albums WHERE album_id='album_a'").fetchone()[0],
                         'Shared catalog edit')
        self.assertEqual(self.conn.execute("SELECT user_id FROM public.users").fetchall(), [(1,)])
        self.assertEqual(self.conn.execute("SELECT listened_ms FROM public.history").fetchall(), [(30000,)])

    def test_audio_features_load_repeatably_and_bad_values_roll_back_catalog(self):
        from setup_database import import_catalog
        self.load_catalog()
        self.assertEqual(self.conn.execute("SELECT count(*) FROM public.song_features").fetchone()[0], 4)
        self.assertEqual(import_catalog(self.conn, self.data_dir)["song_features"], 0)
        source = Path(self.data_dir, "spotify_cleaned.csv")
        original = pd.read_csv(source)
        for feature, invalid in (('energy', float('nan')), ('energy', float('inf')), ('energy', 1.1),
                                 ('key', 5.5), ('key', 12), ('mode', .5), ('mode', 2)):
            data = original.copy()
            data[feature] = data[feature].astype(float)
            data.loc[data.track_id == 'track_a', feature] = invalid
            data.to_csv(source, index=False)
            with self.subTest(feature=feature, value=invalid), self.assertRaises((ValueError, psycopg.errors.CheckViolation)):
                import_catalog(self.conn, self.data_dir)
        self.assertEqual(self.conn.execute("SELECT energy FROM public.song_features WHERE track_id='track_a'").fetchone()[0], .6)

    def test_zero_partial_full_and_repeated_listens_are_valid(self):
        self.load_listener()
        ids = [self.listen(listened=duration) for duration in (0, 30000, 60000, 60000)]
        self.assertEqual(len(set(ids)), 4)
        self.conn.execute("UPDATE public.history SET listened_ms=60000 WHERE history_id=%s", (ids[1],))
        self.assertEqual(self.conn.execute("SELECT listened_ms FROM public.history ORDER BY history_id").fetchall(),
                         [(0,), (60000,), (60000,), (60000,)])

    def test_invalid_listening_insert_leaves_existing_events_unchanged(self):
        self.load_listener()
        existing = self.listen()
        for duration in (60001, -1):
            with self.subTest(duration=duration), self.assertRaises(psycopg.errors.CheckViolation) as error:
                with self.conn.transaction():
                    self.listen(listened=duration)
            self.assertEqual(error.exception.sqlstate, "23514")
        self.assertEqual(self.conn.execute("SELECT history_id,listened_ms FROM public.history").fetchall(),
                         [(existing, 30000)])

    def test_invalid_listening_updates_preserve_original_event(self):
        self.load_listener()
        event = self.listen("track_b", 90000)
        statements = ["UPDATE public.history SET listened_ms=120001 WHERE history_id=%s",
                      "UPDATE public.history SET track_id='track_a' WHERE history_id=%s"]
        for statement in statements:
            with self.subTest(statement=statement), self.assertRaises(psycopg.errors.CheckViolation) as error:
                with self.conn.transaction():
                    self.conn.execute(statement, (event,))
            self.assertEqual(error.exception.sqlstate, "23514")
            self.assertEqual(self.conn.execute("SELECT track_id,listened_ms FROM public.history WHERE history_id=%s", (event,)).fetchone(),
                             ("track_b", 90000))
        self.conn.execute("UPDATE public.history SET track_id='track_c',listened_ms=240000 WHERE history_id=%s", (event,))
        self.assertEqual(self.conn.execute("SELECT track_id,listened_ms FROM public.history WHERE history_id=%s", (event,)).fetchone(),
                         ("track_c", 240000))

    def test_song_duration_edits_preserve_existing_listens(self):
        self.load_listener()
        self.listen("track_b", 90000)
        self.listen("track_b", 30000)
        with self.assertRaises(psycopg.errors.CheckViolation) as error:
            with self.conn.transaction():
                self.conn.execute("UPDATE public.songs SET duration_ms=89999 WHERE track_id='track_b'")
        self.assertEqual(error.exception.sqlstate, "23514")
        self.assertEqual(self.conn.execute("SELECT duration_ms FROM public.songs WHERE track_id='track_b'").fetchone()[0], 120000)
        for duration in (180000, 90000, 90000):
            self.conn.execute("UPDATE public.songs SET duration_ms=%s WHERE track_id='track_b'", (duration,))
        self.conn.execute("UPDATE public.songs SET duration_ms=1 WHERE track_id='track_d'")
        with self.assertRaises(psycopg.errors.CheckViolation):
            with self.conn.transaction():
                self.conn.execute("UPDATE public.songs SET duration_ms=0 WHERE track_id='track_d'")
        self.assertEqual(self.conn.execute("SELECT duration_ms FROM public.songs WHERE track_id='track_d'").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT listened_ms FROM public.history ORDER BY history_id").fetchall(), [(90000,), (30000,)])

    def test_duplicate_primary_and_unique_keys_are_rejected(self):
        self.load_listener()
        self.conn.execute("INSERT INTO public.track_likes VALUES (1,'track_a','2026-08-01T12:00:00Z')")
        run_id = self.conn.execute("""INSERT INTO public.recommendation_runs
            (user_id,method,history_cutoff,requested_k)
            VALUES (1,'popularity_v1','2026-09-01T00:00:00Z',2) RETURNING run_id""").fetchone()[0]
        self.conn.execute("INSERT INTO public.recommendation_items VALUES (%s,'track_a',1,80)", (run_id,))
        duplicates = [
            ("INSERT INTO public.users VALUES (1,'duplicate')", (), "users_pkey"),
            ("INSERT INTO public.track_likes VALUES (1,'track_a',CURRENT_TIMESTAMP)", (), "track_likes_pkey"),
            ("INSERT INTO public.recommendation_items VALUES (%s,'track_b',1,60)", (run_id,), "recommendation_items_run_id_rank_key"),
        ]
        for statement, parameters, constraint in duplicates:
            with self.subTest(constraint=constraint), self.assertRaises(psycopg.errors.UniqueViolation) as error:
                with self.conn.transaction():
                    self.conn.execute(statement, parameters)
            self.assertEqual(error.exception.diag.constraint_name, constraint)
        self.assertEqual(self.conn.execute("SELECT username FROM public.users WHERE user_id=1").fetchone()[0], "listener")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM public.track_likes").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT track_id,rank FROM public.recommendation_items").fetchall(), [("track_a", 1)])

    def check_fixed_snapshot_duration_edit(self, isolation):
        self.conn.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
        self.load_listener()
        # Even a seemingly safe reduction must not rely on a fixed snapshot.
        with self.assertRaisesRegex(psycopg.errors.FeatureNotSupported, "READ COMMITTED"):
            with self.conn.transaction():
                self.conn.execute("UPDATE public.songs SET duration_ms=30000 WHERE track_id='track_a'")
        self.conn.execute("UPDATE public.songs SET duration_ms=60000 WHERE track_id='track_a'")
        self.conn.execute("UPDATE public.songs SET duration_ms=90000 WHERE track_id='track_a'")
        self.listen(listened=90000)

    def test_repeatable_read_rejects_duration_decrease(self):
        self.check_fixed_snapshot_duration_edit("REPEATABLE READ")

    def test_serializable_rejects_duration_decrease(self):
        self.check_fixed_snapshot_duration_edit("SERIALIZABLE")

    def test_invalid_listening_references_are_rejected(self):
        self.load_listener()
        for track, user in [("missing_track", 1), ("track_a", 999)]:
            with self.subTest(track=track, user=user), self.assertRaises(psycopg.errors.ForeignKeyViolation):
                with self.conn.transaction():
                    self.listen(track, user=user)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM public.history").fetchone()[0], 0)

    def test_listening_failure_rolls_back_earlier_batch_writes(self):
        self.load_listener()
        existing = self.listen()
        with self.assertRaises(psycopg.errors.CheckViolation):
            with self.conn.transaction():
                self.conn.execute("INSERT INTO public.users VALUES (2,'batch listener')")
                self.listen("track_b", 120000, user=2)
                self.conn.execute("UPDATE public.songs SET duration_ms=40000 WHERE track_id='track_a'")
                self.listen(listened=50000, user=2)
        self.assertEqual(self.conn.execute("SELECT history_id,listened_ms FROM public.history").fetchall(), [(existing, 30000)])
        self.assertIsNone(self.conn.execute("SELECT 1 FROM public.users WHERE user_id=2").fetchone())
        self.assertEqual(self.conn.execute("SELECT duration_ms FROM public.songs WHERE track_id='track_a'").fetchone()[0], 60000)

    def test_catalog_rerun_preserves_rows_without_duplicates(self):
        from setup_database import import_catalog
        first = self.load_catalog()
        self.assertEqual(first, {"artists": 2, "genres": 2, "albums": 2, "songs": 4, "song_genres": 5, "song_features": 4})
        self.assertTrue(all(count == 0 for count in import_catalog(self.conn, self.data_dir).values()))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM public.songs").fetchone()[0], 4)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM public.song_genres").fetchone()[0], 5)

    def test_catalog_conflict_preserves_existing_values(self):
        from setup_database import import_catalog
        self.load_catalog()
        artists = Path(self.data_dir, "artists.csv")
        artists.write_text(artists.read_text() + "3,Must Not Import\n")
        songs = Path(self.data_dir, "songs.csv")
        songs.write_text(songs.read_text().replace("Song A", "Changed Title"))
        with self.assertRaises(ValueError):
            import_catalog(self.conn, self.data_dir)
        self.assertEqual(self.conn.execute("SELECT track_name FROM public.songs WHERE track_id='track_a'").fetchone()[0], "Song A")
        self.assertIsNone(self.conn.execute("SELECT 1 FROM public.artists WHERE artist_id=3").fetchone())

    def test_foreign_key_failure_rolls_back_earlier_table_inserts(self):
        from setup_database import import_catalog, initialize_schema
        initialize_schema(self.conn)
        albums = Path(self.data_dir, "albums.csv")
        albums.write_text(albums.read_text() + "invalid_album,Missing Artist,2020,999\n")
        with self.assertRaises(psycopg.errors.ForeignKeyViolation):
            import_catalog(self.conn, self.data_dir)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM public.artists").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM public.genres").fetchone()[0], 0)

    def test_bad_catalog_files_fail_without_partial_import(self):
        from setup_database import import_catalog, initialize_schema
        initialize_schema(self.conn)
        songs = Path(self.data_dir, "songs.csv")
        valid = songs.read_text()
        with self.subTest("wrong header"):
            songs.write_text(valid.replace("duration_ms", "wrong_column", 1))
            with self.assertRaises(ValueError):
                import_catalog(self.conn, self.data_dir)
        with self.subTest("invalid duration"):
            # Change the normalized field directly to exercise DB validation.
            songs.write_text(valid)
            normalized = pd.read_csv(songs)
            normalized.loc[0, "duration_ms"] = 0
            normalized.to_csv(songs, index=False)
            with self.assertRaises(psycopg.errors.CheckViolation):
                import_catalog(self.conn, self.data_dir)
        with self.subTest("missing source"):
            songs.unlink()
            with self.assertRaises(FileNotFoundError):
                import_catalog(self.conn, self.data_dir)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM public.artists").fetchone()[0], 0)

    def test_missing_primary_genre_pair_rejects_incomplete_bridge(self):
        from setup_database import import_catalog, initialize_schema
        initialize_schema(self.conn)
        bridge = Path(self.data_dir, "song_genres.csv")
        pairs = pd.read_csv(bridge)
        pairs = pairs[~((pairs["track_id"] == "track_a") & (pairs["genre_id"] == 1))]
        pairs.to_csv(bridge, index=False)
        with self.assertRaisesRegex(ValueError, "Incomplete song_genres"):
            import_catalog(self.conn, self.data_dir)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM public.artists").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM public.songs").fetchone()[0], 0)

    def test_full_setup_failure_rolls_back_schema_catalog_and_seed(self):
        from pipeline.seed import seed
        with self.assertRaisesRegex(RuntimeError, "injected failure"):
            with self.conn.transaction():
                self.load_catalog()
                self.assertEqual(seed(self.conn)["users"], 100)
                raise RuntimeError("injected failure")
        self.assertIsNone(self.conn.execute("SELECT to_regclass('public.songs')").fetchone()[0])
        self.assertIsNone(self.conn.execute("SELECT to_regclass('public.users')").fetchone()[0])

    def test_seed_rerun_preserves_unlikes_and_manual_timestamps(self):
        from pipeline.seed import seed
        self.load_catalog()
        first = seed(self.conn)
        self.assertEqual(first["users"], 100)
        self.assertGreater(first["history"], 0)
        likes = self.conn.execute("SELECT user_id,track_id FROM public.track_likes ORDER BY user_id,track_id LIMIT 2").fetchall()
        self.assertEqual(len(likes), 2)
        self.conn.execute("DELETE FROM public.track_likes WHERE user_id=%s AND track_id=%s", likes[0])
        manual_time = datetime(2026, 4, 1, tzinfo=timezone.utc)
        self.conn.execute("UPDATE public.track_likes SET liked_when=%s WHERE user_id=%s AND track_id=%s", (manual_time, *likes[1]))
        self.assertEqual(seed(self.conn), {"users": 0, "history": 0, "track_likes": 0})
        self.assertIsNone(self.conn.execute("SELECT 1 FROM public.track_likes WHERE user_id=%s AND track_id=%s", likes[0]).fetchone())
        self.assertEqual(self.conn.execute("SELECT liked_when FROM public.track_likes WHERE user_id=%s AND track_id=%s", likes[1]).fetchone()[0], manual_time)

    def test_conflicting_synthetic_dataset_is_rejected(self):
        from pipeline.seed import FIRST_ID, seed
        self.load_catalog()
        seed(self.conn)
        before = self.conn.execute("SELECT count(*) FROM public.history").fetchone()[0]
        self.conn.execute("UPDATE public.users SET username='conflicting_name' WHERE user_id=%s", (FIRST_ID,))
        with self.assertRaises(ValueError):
            seed(self.conn)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM public.history").fetchone()[0], before)


if __name__ == "__main__":
    unittest.main()
