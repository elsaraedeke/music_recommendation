"""Import public Last.fm scrobbles that match the song catalog."""

import argparse
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import psycopg
from dotenv import load_dotenv

from db import get_connection


class LastfmError(ValueError):
    """A Last.fm request could not be completed."""


@dataclass(frozen=True)
class Scrobble:
    artist: str
    title: str
    played_when: datetime


def _username(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", value.strip()):
        raise LastfmError("Enter a valid Last.fm username.")
    return value.strip().lower()


def _request(parameters):
    request = Request("https://ws.audioscrobbler.com/2.0/?" + urlencode(parameters),
                      headers={"User-Agent": "MusicRecommendation/0.1"})
    http_failed = False
    try:
        with urlopen(request, timeout=15) as response:
            raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise LastfmError("Last.fm returned an unexpectedly large response. Try again later.")
        payload = json.loads(raw)
    except HTTPError as error:
        if error.code == 429:
            error.close()
            raise LastfmError("Last.fm is limiting requests. Try again later.") from None
        http_failed = True
        try:
            raw = error.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ValueError
            payload = json.loads(raw)
        except (ValueError, UnicodeError, OSError):
            raise LastfmError("Last.fm could not complete the request. Check that the profile is public and try again.") from None
        finally:
            error.close()
    except (URLError, TimeoutError, OSError):
        raise LastfmError("Could not reach Last.fm. Try again later.") from None
    except (ValueError, UnicodeError):
        raise LastfmError("Last.fm returned an invalid response. Try again later.") from None
    if not isinstance(payload, dict):
        raise LastfmError("Last.fm returned an invalid response. Try again later.")
    if "error" in payload:
        messages = {
            "6": "Last.fm could not find this user. Check the username and profile visibility.",
            "10": "The Last.fm API key is invalid. Check LASTFM_API_KEY.",
            "17": "This Last.fm history is private.",
            "26": "The Last.fm API key is suspended.",
            "29": "Last.fm is limiting requests. Try again later.",
            "33": "The Last.fm API key owner needs an active Pro subscription.",
        }
        raise LastfmError(messages.get(str(payload["error"]), "Last.fm could not complete the request. Try again later."))
    if http_failed:
        raise LastfmError("Last.fm could not complete the request. Check that the profile is public and try again.")
    return payload


def fetch_recent_tracks(username, api_key=None, limit=1000):
    """Fetch up to 1,000 timestamped scrobbles, with one fixed end time across pages."""
    username = _username(username)
    if api_key is None:
        load_dotenv(Path(__file__).resolve().with_name(".env"))
        api_key = os.environ.get("LASTFM_API_KEY")
    if not api_key or not api_key.strip():
        raise LastfmError("Set LASTFM_API_KEY in the project .env file.")
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("The import limit must be an integer from 1 to 1,000.")
    end = int(datetime.now(timezone.utc).timestamp())
    page_size = min(limit, 200)
    scrobbles = []
    for page in range(1, (limit + page_size - 1) // page_size + 1):
        payload = _request({"method": "user.getRecentTracks", "user": username,
                            "api_key": api_key.strip(), "format": "json", "limit": page_size,
                            "page": page, "to": end})
        try:
            recent = payload["recenttracks"]
            attributes = recent["@attr"]
            canonical = _username(attributes["user"])
            total_pages = int(attributes["totalPages"])
            if canonical != username or total_pages < 0 or int(attributes["page"]) != page:
                raise ValueError
            tracks = recent["track"]
            if isinstance(tracks, dict):
                tracks = [tracks]
            if not isinstance(tracks, list):
                raise ValueError
            for track in tracks:
                if str(track.get("@attr", {}).get("nowplaying", "")).lower() == "true":
                    continue
                artist, title = track["artist"]["#text"], track["name"]
                stamp = int(track["date"]["uts"])
                if not isinstance(artist, str) or not artist.strip() or not isinstance(title, str) or not title.strip():
                    raise ValueError
                if not 0 <= stamp <= end:
                    raise ValueError
                scrobbles.append(Scrobble(artist.strip(), title.strip(), datetime.fromtimestamp(stamp, timezone.utc)))
                if len(scrobbles) == limit:
                    break
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            raise LastfmError("Last.fm returned incomplete history. No data was imported. Try again later.") from None
        if len(scrobbles) == limit or page >= total_pages:
            break
    return username, scrobbles


def import_history(conn, username, scrobbles):
    """Create a separate listener and save matching scrobbles in one transaction."""
    username = _username(username)
    scrobbles = list(scrobbles)
    if len(scrobbles) > 1000:
        raise ValueError("Import at most 1,000 scrobbles at a time.")
    for event in scrobbles:
        if (not isinstance(event, Scrobble) or not isinstance(event.artist, str) or not event.artist.strip()
                or not isinstance(event.title, str) or not event.title.strip()
                or not isinstance(event.played_when, datetime) or event.played_when.utcoffset() is None):
            raise ValueError("Each scrobble needs an artist, title, and timestamp with a timezone.")
    normalize = lambda value: " ".join(value.casefold().split())
    with conn.transaction():
        # Users have manually assigned IDs. Serialize allocation and repeat imports.
        conn.execute("LOCK TABLE public.users IN SHARE ROW EXCLUSIVE MODE")
        row = conn.execute("SELECT user_id FROM public.lastfm_accounts WHERE lastfm_username=%s", (username,)).fetchone()
        if row:
            user_id = row[0]
        else:
            user_id = conn.execute("SELECT GREATEST(COALESCE(MAX(user_id),0)+1,1000000) FROM public.users").fetchone()[0]
            conn.execute("INSERT INTO public.users (user_id,username) VALUES (%s,%s)", (user_id, f"Last.fm: {username}"[:100]))
            conn.execute("INSERT INTO public.lastfm_accounts (lastfm_username,user_id) VALUES (%s,%s)", (username, user_id))
        catalog = {}
        for track_id, title, artist in conn.execute("""SELECT s.track_id,s.track_name,a.artist_name
                FROM public.songs s JOIN public.artists a ON a.artist_id=s.artist_id"""):
            catalog.setdefault((normalize(artist), normalize(title)), []).append(track_id)
        matched, unmatched, ambiguous = [], 0, 0
        for event in scrobbles:
            tracks = catalog.get((normalize(event.artist), normalize(event.title)), [])
            if not tracks:
                unmatched += 1
            elif len(tracks) > 1:
                ambiguous += 1
            else:
                matched.append((tracks[0], event.played_when))
        added = 0
        if matched:
            added = len(conn.execute("""INSERT INTO public.history
                (user_id,track_id,played_when,listened_ms,source)
                SELECT %s,track_id,played_when,NULL,'lastfm'
                FROM unnest(%s::text[],%s::timestamptz[]) AS events(track_id,played_when)
                ON CONFLICT (user_id,track_id,played_when) WHERE source='lastfm' DO NOTHING
                RETURNING history_id""", (user_id, [row[0] for row in matched], [row[1] for row in matched])).fetchall())
    return {"user_id": user_id, "fetched": len(scrobbles), "added": added,
            "already_imported": len(matched) - added, "unmatched": unmatched, "ambiguous": ambiguous}


def import_user_data(username):
    name, scrobbles = fetch_recent_tracks(username)
    with get_connection() as conn:
        return import_history(conn, name, scrobbles)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("username", help="Public Last.fm username")
    args = parser.parse_args(argv)
    try:
        result = import_user_data(args.username)
    except LastfmError as error:
        parser.exit(1, f"{error}\n")
    except (psycopg.Error, ValueError, OSError):
        parser.exit(1, "Couldn't import history. Check the database setup and try again.\n")
    print(f"Listener {result['user_id']}: saved {result['added']} plays. "
          f"{result['already_imported']} already imported, {result['unmatched']} unmatched, "
          f"{result['ambiguous']} ambiguous.")


if __name__ == "__main__":
    main()
