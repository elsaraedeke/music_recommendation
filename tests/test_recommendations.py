"""Test recommendations in an empty local database.

Set TEST_DATABASE_URL to a localhost database ending in _test.
Each test rolls back its schema and data. The project .env is not used.
"""

import os
import unittest
from datetime import datetime, timezone
from math import isfinite
from pathlib import Path

import psycopg
from psycopg.conninfo import conninfo_to_dict

from queries.recommend import METHOD_VERSIONS, candidate_query, save_recommendations


ROOT = Path(__file__).resolve().parents[1]
CUTOFF = datetime(2026, 9, 1, tzinfo=timezone.utc)
FIXTURE = """
INSERT INTO public.artists VALUES (1, 'Fixture artist');
INSERT INTO public.genres VALUES (1, 'pop'), (2, 'rock'), (3, 'jazz');
INSERT INTO public.users VALUES (1, 'active listener'), (2, 'new listener');
INSERT INTO public.albums VALUES ('fixture_album', 'Fixture album', '2020', 1);
"""


class RecommendationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.database_url = os.environ.get("TEST_DATABASE_URL")
        if not cls.database_url:
            raise unittest.SkipTest("Set TEST_DATABASE_URL to an empty local database ending in _test.")
        details = conninfo_to_dict(cls.database_url)
        if details.get("host") not in {"localhost", "127.0.0.1", "::1"} or not details.get("dbname", "").endswith("_test"):
            raise RuntimeError("Recommendation tests require an explicit localhost *_test database.")
        if any(key in details for key in ("hostaddr", "service")) or any(os.environ.get(key) for key in ("PGHOSTADDR", "PGSERVICE")):
            raise RuntimeError("Do not use hostaddr/service overrides for recommendation tests.")
        with psycopg.connect(cls.database_url, connect_timeout=10) as conn:
            tables = conn.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'").fetchall()
            if tables:
                raise RuntimeError("Use an empty test database. Existing tables will never be dropped.")

    def setUp(self):
        self.conn = psycopg.connect(self.database_url, connect_timeout=10)
        self.conn.execute((ROOT / "database/schema.sql").read_text(), prepare=False)
        self.conn.execute(FIXTURE, prepare=False)

    def tearDown(self):
        self.conn.rollback()
        self.conn.close()

    def song(self, track, genres=(1,), duration=180000, popularity=50):
        self.conn.execute("""INSERT INTO public.songs VALUES
            (%s,%s,1,%s,'fixture_album',%s,'fixture_subgenre',%s)""",
            (track, track, popularity, genres[0], duration))
        with self.conn.cursor() as cur:
            cur.executemany("INSERT INTO public.song_genres VALUES (%s,%s)", [(track, genre) for genre in genres])

    def listen(self, track, listened=180000, played="2026-08-01T12:00:00Z", user=1):
        self.conn.execute("""INSERT INTO public.history(user_id,track_id,played_when,listened_ms)
            VALUES (%s,%s,%s,%s)""", (user, track, played, listened))

    def recommend(self, method="genre", user=1, cutoff=CUTOFF, k=10):
        return self.conn.execute(candidate_query(method), {"user_id": user, "cutoff": cutoff, "k": k}).fetchall()

    def features(self, track, danceability=0.5, energy=0.5, loudness=-27.5, others=0.5, tempo=150,
                 key=None, mode=None):
        self.conn.execute("""INSERT INTO public.song_features
            (track_id,danceability,energy,loudness,speechiness,acousticness,instrumentalness,liveness,valence,tempo,key,mode)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (track, danceability, energy, loudness, others, others, others, others, others, tempo,
             round(others * 10) if key is None else key, int(others >= 0.5) if mode is None else mode))

    def test_audio_uses_three_consistent_normalized_features_in_favorite_genre(self):
        for track in ("heard_a", "heard_b", "close", "far", "missing"):
            self.song(track, popularity=99 if track == "far" else 1)
        self.song("other_genre", genres=(2,), popularity=100)
        self.features("heard_a", danceability=0.4, others=0, tempo=0)
        self.features("heard_b", danceability=0.6, others=1, tempo=300)
        self.features("close", others=1, tempo=300)
        self.features("far", danceability=0.9, energy=0.9, loudness=5)
        self.features("other_genre")
        self.listen("heard_a")
        self.listen("heard_b")
        rows = self.recommend("audio")
        self.assertEqual([row[0] for row in rows], ["close", "far", "missing", "other_genre"])
        self.assertEqual(float(rows[0][3]), 3)
        self.assertAlmostEqual(float(rows[1][3]), 2.56666667, places=7)
        self.assertTrue(all(len(row) == 4 and isfinite(float(row[3])) for row in rows))
        self.assertGreater(rows[1][3], rows[2][3])
        self.assertEqual(rows, self.recommend("audio"))
        self.assertEqual(rows[:2], self.recommend("audio", k=2))

    def test_audio_uses_nine_features_without_key_and_mode(self):
        for track in ("heard", "candidate_a", "candidate_b"):
            self.song(track)
            self.features(track)
        self.listen("heard")
        before = self.recommend("audio")
        self.conn.execute("""UPDATE public.song_features SET key=11,mode=0
            WHERE track_id IN ('heard','candidate_b')""")
        self.assertEqual(before, self.recommend("audio"))
        self.assertEqual([float(row[3]) for row in before], [3, 3])

    def test_audio_constant_selected_features_still_penalize_differences(self):
        for track in ("heard_a", "heard_b", "close", "far"):
            self.song(track, popularity=99 if track == "far" else 1)
            self.features(track)
        self.conn.execute("""UPDATE public.song_features
            SET danceability=0.9, energy=0.9, loudness=5 WHERE track_id='far'""")
        self.conn.execute("""UPDATE public.song_features
            SET speechiness=1, acousticness=1, instrumentalness=1,
                liveness=1, valence=1, tempo=300 WHERE track_id='close'""")
        self.listen("heard_a")
        self.listen("heard_b")
        rows = self.recommend("audio")
        self.assertEqual([row[0] for row in rows], ["close", "far"])
        self.assertEqual(float(rows[0][3]), 3)
        self.assertAlmostEqual(float(rows[1][3]), 2.56666667, places=7)

    def test_audio_rounded_score_ties_use_popularity_then_track_id(self):
        for track in ("heard_a", "heard_b", "exact"):
            self.song(track, popularity=0)
            self.features(track)
        for track in ("near_b", "near_a"):
            self.song(track, popularity=100)
            self.features(track, danceability=0.5000000001)
        self.listen("heard_a")
        self.listen("heard_b")
        rows = self.recommend("audio")
        self.assertEqual([row[0] for row in rows], ["near_a", "near_b", "exact"])
        self.assertEqual([float(row[3]) for row in rows], [3, 3, 3])

    def test_audio_without_genre_labels_falls_back_to_popularity(self):
        for track in ("heard_a", "heard_b", "audio_match"):
            self.song(track, popularity=0)
            self.features(track)
        self.song("missing_features", popularity=100)
        self.listen("heard_a")
        self.listen("heard_b")
        self.conn.execute("DELETE FROM public.song_genres")
        rows = self.recommend("audio")
        self.assertEqual(rows, self.recommend("popularity"))
        self.assertEqual([row[0] for row in rows], ["missing_features", "audio_match"])
        self.assertTrue(all(isfinite(float(row[3])) for row in rows))

    def test_audio_profile_weights_completion_and_ignores_zero_time(self):
        for track in ("heard_low", "heard_high", "center", "near_high", "zero"):
            self.song(track)
        self.features("heard_low", danceability=0, energy=0, loudness=-60, others=0, tempo=0)
        for track in ("heard_high", "zero"):
            self.features(track, danceability=1, energy=1, loudness=5, others=1, tempo=300)
        self.features("center")
        self.features("near_high", danceability=0.9, energy=0.9, loudness=-1.5, others=0.9, tempo=270)
        self.listen("heard_low", listened=18000)
        self.listen("heard_high")
        self.listen("zero", listened=0)
        rows = self.recommend("audio")
        self.assertEqual([row[0] for row in rows], ["near_high", "center"])
        self.assertAlmostEqual(float(rows[0][3]), 2.99090909, places=7)
        self.assertAlmostEqual(float(rows[1][3]), 2.59090909, places=7)

    def test_audio_profile_and_exclusions_use_only_this_user_before_cutoff(self):
        for track in ("heard_a", "heard_b", "center", "far"):
            self.song(track)
        self.features("heard_a", danceability=0, energy=0, loudness=-60, others=0, tempo=0)
        self.features("heard_b", danceability=1, energy=1, loudness=5, others=1, tempo=300)
        self.features("center")
        self.features("far", danceability=0.9, energy=0.9, loudness=-1.5, others=0.9, tempo=270)
        self.listen("heard_a")
        self.listen("heard_b")
        rows = self.recommend("audio")
        self.listen("center", user=2)
        self.listen("far", user=2)
        self.listen("center", played="2026-09-01T00:00:00Z")
        self.listen("far", played="2026-09-03T12:00:00Z")
        self.assertEqual(rows, self.recommend("audio"))

    def test_audio_falls_back_when_history_or_features_are_missing(self):
        self.song("heard")
        self.song("popular", genres=(2,), popularity=99)
        self.song("match", popularity=1)
        self.assertEqual(self.recommend("audio"), self.recommend("popularity"))
        self.assertEqual(self.recommend("audio", user=999), [])
        self.listen("heard")
        self.assertEqual(self.recommend("audio"), self.recommend("genre"))
        for track in ("heard", "popular", "match"):
            self.features(track)
        rows = self.recommend("audio")
        self.assertEqual([row[0] for row in rows], ["match", "popular"])
        self.assertEqual([float(row[3]) for row in rows], [3, 0])

    def test_cutoff_clamps_partial_listens_for_genre_and_audio(self):
        self.song("heard_a")
        self.song("heard_b", genres=(2,))
        self.song("candidate_a")
        self.song("candidate_b", genres=(2,))
        self.listen("heard_a")
        self.listen("heard_b", played="2026-08-31T23:59:00Z")
        for method in ("genre", "audio"):
            with self.subTest(method=method):
                rows = self.recommend(method)
                self.assertEqual([row[0] for row in rows], ["candidate_a", "candidate_b"])
                self.assertAlmostEqual(float(rows[0][3]), 0.75)
                self.assertAlmostEqual(float(rows[1][3]), 0.25)

    def test_scrobbles_contribute_preferences_without_inventing_duration(self):
        self.song("partial")
        self.song("scrobbled", genres=(2,))
        self.song("candidate_a")
        self.song("candidate_b", genres=(2,))
        self.listen("partial", listened=90000)
        self.conn.execute("""INSERT INTO public.history
            (user_id,track_id,played_when,listened_ms,source)
            VALUES (1,'scrobbled','2026-08-01T12:00:00Z',NULL,'lastfm')""")
        for track in ("partial", "scrobbled", "candidate_a", "candidate_b"):
            self.features(track)
        self.assertEqual([row[0] for row in self.recommend("genre")], ["candidate_b", "candidate_a"])
        audio = self.recommend("audio")
        self.assertEqual([row[0] for row in audio], ["candidate_b", "candidate_a"])
        self.assertEqual(float(audio[0][3]), 3)
        self.assertAlmostEqual(float(audio[1][3]), 1 / 3)
        self.assertIsNone(self.conn.execute("""SELECT listened_ms FROM public.history
            WHERE track_id = 'scrobbled'""").fetchone()[0])

    def test_cold_start_matches_popularity_and_unknown_user_has_no_results(self):
        self.song("popular", popularity=99)
        self.song("other", genres=(2,), popularity=10)
        self.assertEqual(self.recommend(user=2), self.recommend("popularity", user=2))
        self.assertEqual(self.recommend(user=999), [])

    def test_excludes_only_history_before_cutoff_and_is_deterministic(self):
        for track in ("heard", "future", "unheard", "another"):
            self.song(track)
        self.listen("heard")
        self.listen("future", played="2026-09-01T00:00:00Z")
        rows = self.recommend(k=3)
        tracks = [row[0] for row in rows]
        self.assertNotIn("heard", tracks)
        self.assertIn("future", tracks)
        self.assertEqual(len(tracks), len(set(tracks)))
        self.assertLessEqual(len(tracks), 3)
        self.assertEqual(rows, self.recommend(k=3))
        self.assertEqual(self.recommend(k=2), rows[:2])

    def test_future_history_does_not_change_scores_or_rankings(self):
        self.song("heard", genres=(1,))
        self.song("candidate", genres=(1,))
        self.song("other_genre", genres=(2,))
        self.listen("heard")
        before = self.recommend()
        self.listen("other_genre", played="2026-09-03T12:00:00Z")
        self.assertEqual(before, self.recommend())

    def test_equivalent_timezone_cutoffs_return_identical_results(self):
        self.song("heard")
        self.song("candidate")
        self.listen("heard", played="2026-08-31T23:30:00Z")
        offset_cutoff = datetime.fromisoformat("2026-08-31T20:00:00-04:00")
        self.assertEqual(self.recommend(cutoff=CUTOFF), self.recommend(cutoff=offset_cutoff))

    def test_zero_time_history_falls_back_without_recommending_heard_track(self):
        self.song("heard")
        self.song("candidate", popularity=90)
        self.song("another", genres=(2,), popularity=10)
        self.listen("heard", listened=0)
        self.assertEqual(self.recommend(), self.recommend("popularity"))
        self.assertNotIn("heard", {row[0] for row in self.recommend()})

    def test_full_short_and_long_songs_give_equal_preference_evidence(self):
        self.song("heard_short", genres=(1,), duration=60000)
        self.song("heard_long", genres=(2,), duration=600000)
        self.song("candidate_short_genre", genres=(1,))
        self.song("candidate_long_genre", genres=(2,))
        self.listen("heard_short", listened=60000)
        self.listen("heard_long", listened=600000)
        scores = {row[0]: row[3] for row in self.recommend()}
        self.assertEqual(scores["candidate_short_genre"], scores["candidate_long_genre"])

    def test_completion_ratio_outweighs_raw_listening_duration(self):
        self.song("half_short", genres=(1,), duration=60000)
        self.song("tenth_long", genres=(2,), duration=600000)
        self.song("candidate_half", genres=(1,))
        self.song("candidate_tenth", genres=(2,))
        self.listen("half_short", listened=30000)
        self.listen("tenth_long", listened=60000)
        scores = {row[0]: row[3] for row in self.recommend()}
        self.assertGreater(scores["candidate_half"], scores["candidate_tenth"])

    def test_multi_genre_play_splits_its_preference_evidence(self):
        self.song("heard_multi", genres=(1, 2))
        self.song("heard_single", genres=(3,))
        self.song("candidate_one", genres=(1,))
        self.song("candidate_two", genres=(2,))
        self.song("candidate_three", genres=(3,))
        self.listen("heard_multi")
        self.listen("heard_single")
        scores = {row[0]: row[3] for row in self.recommend()}
        self.assertEqual(scores["candidate_one"], scores["candidate_two"])
        self.assertAlmostEqual(float(scores["candidate_three"]), 2 * float(scores["candidate_one"]))

    def test_popularity_fills_short_genre_lists_after_all_matches(self):
        self.song("heard", popularity=100)
        self.listen("heard")
        self.song("match", popularity=0)
        self.song("fallback_b", genres=(2,), popularity=99)
        self.song("fallback_a", genres=(2, 3), popularity=99)
        self.song("zero_popularity", genres=(3,), popularity=0)
        rows = self.recommend(k=4)
        self.assertEqual([row[0] for row in rows],
                         ["match", "fallback_a", "fallback_b", "zero_popularity"])
        self.assertEqual([float(row[3]) for row in rows], [1, 0, 0, 0])
        self.assertEqual(self.recommend(k=2), rows[:2])

    def test_exhausted_catalog_returns_only_available_unheard_songs(self):
        for method in METHOD_VERSIONS:
            self.assertEqual(self.recommend(method), [])
        self.song("only", popularity=0)
        self.features("only")
        for method in METHOD_VERSIONS:
            self.assertEqual(self.recommend(method, user=2), self.recommend("popularity", user=2))
            self.assertEqual([row[0] for row in self.recommend(method)], ["only"])
        self.listen("only")
        self.listen("only", played="2026-08-02T12:00:00Z")
        for method in METHOD_VERSIONS:
            self.assertEqual(self.recommend(method), [])

    def test_saved_runs_keep_order_scores_cutoff_and_version(self):
        self.song("first", popularity=90)
        self.song("second", popularity=20)
        self.features("first")
        self.features("second", danceability=0.9)
        for track in ("heard_a", "heard_b"):
            self.song(track)
            self.features(track)
            self.listen(track)
        self.assertEqual(METHOD_VERSIONS["audio"], "audio_v1")
        for method in METHOD_VERSIONS:
            with self.subTest(method=method):
                expected = self.recommend(method, k=2)
                run_id = save_recommendations(self.conn, 1, method, CUTOFF, 2)
                self.assertEqual(self.conn.execute("""SELECT user_id,method,history_cutoff,requested_k
                    FROM public.recommendation_runs WHERE run_id=%s""", (run_id,)).fetchone(),
                    (1, METHOD_VERSIONS[method], CUTOFF, 2))
                self.assertEqual(self.conn.execute("""SELECT track_id,rank,score
                    FROM public.recommendation_items WHERE run_id=%s ORDER BY rank""", (run_id,)).fetchall(),
                    [(row[0], rank, row[3]) for rank, row in enumerate(expected, 1)])

    def test_item_failure_rolls_back_whole_run_and_preserves_earlier_run(self):
        self.song("first", popularity=90)
        self.song("second", popularity=20)
        previous = save_recommendations(self.conn, 2, "popularity", CUTOFF, 1)
        self.conn.execute("""CREATE FUNCTION public.fail_second_item() RETURNS trigger
            LANGUAGE plpgsql AS $$ BEGIN
                IF NEW.rank = 2 THEN
                    IF NOT EXISTS (SELECT 1 FROM public.recommendation_items
                                   WHERE run_id=NEW.run_id AND rank=1) THEN
                        RAISE EXCEPTION 'First item was not inserted';
                    END IF;
                    RAISE EXCEPTION 'Fixture item failure' USING ERRCODE='23514';
                END IF;
                RETURN NEW;
            END $$;
            CREATE TRIGGER fail_second_item BEFORE INSERT ON public.recommendation_items
            FOR EACH ROW EXECUTE FUNCTION public.fail_second_item();""", prepare=False)
        with self.assertRaisesRegex(psycopg.errors.CheckViolation, "Fixture item failure"):
            save_recommendations(self.conn, 1, "genre", CUTOFF, 2)
        self.assertEqual(self.conn.execute("SELECT run_id FROM public.recommendation_runs").fetchall(), [(previous,)])
        self.assertEqual(self.conn.execute("SELECT run_id,track_id,rank FROM public.recommendation_items").fetchall(),
                         [(previous, "first", 1)])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM public.songs").fetchone()[0], 2)

    def test_empty_run_is_valid_and_unknown_user_creates_no_run(self):
        run_id = save_recommendations(self.conn, 1, "genre", CUTOFF, 10)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM public.recommendation_items").fetchone()[0], 0)
        with self.assertRaises(psycopg.errors.ForeignKeyViolation):
            save_recommendations(self.conn, 999, "genre", CUTOFF, 10)
        self.assertEqual(self.conn.execute("SELECT run_id FROM public.recommendation_runs").fetchall(), [(run_id,)])

    def test_invalid_options_do_not_create_saved_runs(self):
        options = [("invalid", CUTOFF, 10), ("genre", CUTOFF.replace(tzinfo=None), 10)]
        options += [("genre", CUTOFF, k) for k in (0, -1, 51, 1.5, True)]
        for method, cutoff, k in options:
            with self.subTest(method=method, cutoff=cutoff, k=k), self.assertRaises(ValueError):
                save_recommendations(self.conn, 1, method, cutoff, k)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM public.recommendation_runs").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
