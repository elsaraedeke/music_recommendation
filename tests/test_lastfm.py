"""Last.fm imports use mocked HTTP and an empty localhost test database."""

import io
import importlib
import json
import os
import unittest
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlparse

import psycopg
from psycopg.conninfo import conninfo_to_dict

from lastfm import LastfmError, Scrobble, fetch_recent_tracks, import_history


STAMP = datetime(2026, 1, 1, tzinfo=timezone.utc)


def track(title="Song A", artist="Artist A", stamp=STAMP):
    return {"name": title, "artist": {"#text": artist}, "date": {"uts": str(int(stamp.timestamp()))}}


def response(tracks, page=1, total_pages=1):
    return {"recenttracks": {"@attr": {"user": "Listener", "page": str(page), "totalPages": str(total_pages)}, "track": tracks}}


def wire(payload):
    return io.BytesIO(json.dumps(payload).encode())


class LastfmCommandTests(unittest.TestCase):
    def test_importing_command_does_not_access_api_or_database(self):
        with patch("lastfm.fetch_recent_tracks") as fetch, patch("db.get_connection") as connect:
            module = importlib.import_module("import_csv")
            importlib.reload(module)
            fetch.assert_not_called()
            connect.assert_not_called()
        importlib.reload(module)

    def test_api_failure_stops_command_before_database_access(self):
        import import_csv
        error_output = io.StringIO()
        with patch.object(import_csv, "fetch_recent_tracks", side_effect=LastfmError("This history is private.")), \
             patch.object(import_csv, "get_connection") as connect, redirect_stderr(error_output):
            with self.assertRaises(SystemExit) as error:
                import_csv.main(["listener"])
            self.assertEqual(error.exception.code, 1)
            connect.assert_not_called()
        self.assertIn("This history is private.", error_output.getvalue())


class LastfmRequestTests(unittest.TestCase):
    def test_pagination_uses_fixed_cutoff_and_skips_now_playing(self):
        playing = {"@attr": {"nowplaying": "true"}, "name": "Still playing"}
        with patch("lastfm.urlopen", side_effect=[wire(response([playing] + [track()] * 200, 1, 2)),
                                                  wire(response([track("Song B")], 2, 2))]) as request:
            username, events = fetch_recent_tracks(" Listener ", "test-key", limit=201)
        self.assertEqual(username, "listener")
        self.assertEqual(len(events), 201)
        self.assertEqual(events[-1].title, "Song B")
        self.assertEqual(events[0].played_when, STAMP)
        arguments = [parse_qs(urlparse(call.args[0].full_url).query) for call in request.call_args_list]
        self.assertEqual([query["page"] for query in arguments], [["1"], ["2"]])
        self.assertEqual(arguments[0]["to"], arguments[1]["to"])
        self.assertEqual(arguments[0]["limit"], ["200"])

    def test_empty_history_and_single_object_are_supported(self):
        with patch("lastfm.urlopen", return_value=wire(response([], total_pages=0))):
            self.assertEqual(fetch_recent_tracks("listener", "test-key"), ("listener", []))
        with patch("lastfm.urlopen", return_value=wire(response(track()))):
            self.assertEqual(fetch_recent_tracks("listener", "test-key")[1], [Scrobble("Artist A", "Song A", STAMP)])

    def test_validation_and_missing_key_do_not_send_requests(self):
        with patch.dict(os.environ, {}, clear=True), patch("lastfm.load_dotenv"), patch("lastfm.urlopen") as request:
            for username, key, limit in [("bad user", "key", 1000), ("listener", None, 1000),
                                         ("listener", "key", 0), ("listener", "key", 1001)]:
                with self.subTest(username=username, limit=limit), self.assertRaises(ValueError):
                    fetch_recent_tracks(username, key, limit)
            request.assert_not_called()

    def test_api_and_network_errors_do_not_expose_key_or_remote_messages(self):
        for payload in [{"error": 10, "message": "secret-key"}, {"error": 29}, {"error": 33}, ["wrong response"]]:
            with self.subTest(payload=payload), patch("lastfm.urlopen", return_value=wire(payload)):
                with self.assertRaises(LastfmError) as error:
                    fetch_recent_tracks("listener", "secret-key")
                self.assertNotIn("secret-key", str(error.exception))
        with patch("lastfm.urlopen", side_effect=URLError("URL contains secret-key")):
            with self.assertRaisesRegex(LastfmError, "Could not reach Last.fm") as error:
                fetch_recent_tracks("listener", "secret-key")
            self.assertNotIn("secret-key", str(error.exception))

    def test_malformed_later_page_returns_no_partial_history(self):
        with patch("lastfm.urlopen", side_effect=[wire(response([track()] * 200, 1, 2)),
                                                  wire(response([{"name": "Missing timestamp"}], 2, 2))]):
            with self.assertRaisesRegex(LastfmError, "No data was imported"):
                fetch_recent_tracks("listener", "test-key", limit=201)

    def test_http_errors_preserve_safe_api_guidance(self):
        for code, message in [(33, "active Pro subscription"), (10, "API key is invalid")]:
            failure = HTTPError("https://example.test/?api_key=secret-key", 403, "Forbidden", {},
                                wire({"error": code, "message": "secret-key"}))
            with self.subTest(code=code), patch("lastfm.urlopen", side_effect=failure):
                with self.assertRaisesRegex(LastfmError, message) as error:
                    fetch_recent_tracks("listener", "secret-key")
                self.assertNotIn("secret-key", str(error.exception))
        failure = HTTPError("https://example.test/", 503, "Unavailable", {}, io.BytesIO(b"x" * 2_000_001))
        with patch("lastfm.urlopen", side_effect=failure):
            with self.assertRaisesRegex(LastfmError, "could not complete"):
                fetch_recent_tracks("listener", "secret-key")


class LastfmImportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.database_url = os.environ.get("TEST_DATABASE_URL")
        if not cls.database_url:
            raise unittest.SkipTest("Set TEST_DATABASE_URL to an empty local database ending in _test.")
        details = conninfo_to_dict(cls.database_url)
        if details.get("host") not in {"localhost", "127.0.0.1", "::1"} or not details.get("dbname", "").endswith("_test"):
            raise RuntimeError("Last.fm tests require an explicit localhost *_test database.")
        if any(key in details for key in ("hostaddr", "service")) or any(os.environ.get(key) for key in ("PGHOSTADDR", "PGSERVICE")):
            raise RuntimeError("Do not use hostaddr/service overrides for Last.fm tests.")
        with psycopg.connect(cls.database_url, connect_timeout=10) as conn:
            if conn.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'").fetchall():
                raise RuntimeError("Use an empty test database. Existing tables will never be dropped.")

    def setUp(self):
        self.conn = psycopg.connect(self.database_url, connect_timeout=10)
        schema = Path(__file__).resolve().parents[1] / "database/schema.sql"
        self.conn.execute(schema.read_text(), prepare=False)
        self.conn.execute("""INSERT INTO public.artists VALUES (1,'Artist A');
            INSERT INTO public.genres VALUES (1,'pop');
            INSERT INTO public.albums VALUES ('album','Album','2020',1);
            INSERT INTO public.users VALUES (341100,'synthetic listener');
            INSERT INTO public.songs (track_id,track_name,artist_id,track_popularity,album_id,genre_id,subgenre,duration_ms)
            VALUES ('track_a','Song A',1,90,'album',1,'pop',180000),
                   ('track_b','Song B',1,80,'album',1,'pop',180000),
                   ('ambiguous_a','Same title',1,70,'album',1,'pop',180000),
                   ('ambiguous_b','Same title',1,70,'album',1,'pop',180000);""", prepare=False)

    def tearDown(self):
        self.conn.rollback()
        self.conn.close()

    def test_import_matches_conservatively_and_preserves_unknown_duration(self):
        events = [Scrobble("  ArTiSt   A ", "SONG A", STAMP), Scrobble("Artist A", "Song B", STAMP),
                  Scrobble("Artist A", "Same title", STAMP), Scrobble("Other Artist", "Song A", STAMP)]
        result = import_history(self.conn, "Listener", events)
        self.assertEqual(result, {"user_id": 1000000, "fetched": 4, "added": 2,
                                  "already_imported": 0, "unmatched": 1, "ambiguous": 1})
        self.assertEqual(self.conn.execute("SELECT track_id,listened_ms,source FROM public.history ORDER BY track_id").fetchall(),
                         [("track_a", None, "lastfm"), ("track_b", None, "lastfm")])
        again = import_history(self.conn, "listener", events)
        self.assertEqual(again["user_id"], result["user_id"])
        self.assertEqual((again["added"], again["already_imported"]), (0, 2))
        self.assertEqual(self.conn.execute("SELECT count(*) FROM public.users").fetchone()[0], 2)
        self.assertEqual(self.conn.execute("SELECT lastfm_username FROM public.lastfm_accounts").fetchall(), [("listener",)])

    def test_command_uses_shared_importer_and_reports_results(self):
        import import_csv
        event = Scrobble("Artist A", "Song A", STAMP)
        events = [event, event, Scrobble("Artist A", "Missing", STAMP), Scrobble("Artist A", "Same title", STAMP)]
        output = io.StringIO()
        with patch.object(import_csv, "fetch_recent_tracks", return_value=("canonical", events)), \
             patch.object(import_csv, "get_connection", return_value=nullcontext(self.conn)), redirect_stdout(output):
            import_csv.main(["Canonical"])
        self.assertIn("saved 1 plays. 1 already imported, 1 unmatched, 1 ambiguous", output.getvalue())
        self.assertEqual(self.conn.execute("SELECT lastfm_username FROM public.lastfm_accounts").fetchall(), [("canonical",)])
        self.assertEqual(self.conn.execute("SELECT listened_ms,source FROM public.history").fetchall(), [(None, "lastfm")])

    def test_same_title_with_different_timestamps_remains_separate(self):
        later = datetime(2026, 1, 2, tzinfo=timezone.utc)
        event = Scrobble("Artist A", "Song A", STAMP)
        result = import_history(self.conn, "listener", [event, event, Scrobble("Artist A", "Song A", later)])
        self.assertEqual((result["added"], result["already_imported"]), (2, 1))
        empty = import_history(self.conn, "new_listener", [])
        self.assertEqual(empty["user_id"], result["user_id"] + 1)
        self.assertEqual(empty["added"], 0)

    def test_insert_failure_rolls_back_user_mapping_and_all_events(self):
        self.conn.execute("""CREATE FUNCTION public.reject_scrobble() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN IF NEW.track_id='track_b' THEN RAISE EXCEPTION 'Rejected scrobble' USING ERRCODE='23514'; END IF;
            RETURN NEW; END $$;
            CREATE TRIGGER reject_scrobble BEFORE INSERT ON public.history
            FOR EACH ROW EXECUTE FUNCTION public.reject_scrobble();""", prepare=False)
        with self.assertRaises(psycopg.errors.CheckViolation):
            import_history(self.conn, "listener", [Scrobble("Artist A", "Song A", STAMP), Scrobble("Artist A", "Song B", STAMP)])
        self.assertEqual(self.conn.execute("SELECT count(*) FROM public.lastfm_accounts").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM public.history").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT user_id FROM public.users").fetchall(), [(341100,)])


if __name__ == "__main__":
    unittest.main()
