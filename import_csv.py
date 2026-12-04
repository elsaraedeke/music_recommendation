"""Import public Last.fm history from the command line."""

import argparse

import psycopg

from db import get_connection
from lastfm import LastfmError, fetch_recent_tracks, import_history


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
