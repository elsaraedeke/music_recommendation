import psycopg
import os
from pathlib import Path

from db import get_connection
from dotenv import load_dotenv


from lastfm_export.clients.lastfm import LastFMClient
from lastfm_export.pipelines.lastfm_export import export_scrobbles

def connect_lastfm():
    load_dotenv(Path(__file__).resolve().with_name(".env"))

    lastfm = LastFMClient(
        api_key=os.environ["LASTFM_API_KEY"],
        username=os.getenv("LASTFM_USERNAME"),
        user_agent="my-music-app",
    )
    return lastfm


def import_user_data():

    with get_connection(read_only=True) as conn:

        # Insert csv
        with conn.cursor() as cur:
            sql1 = '''
            CREATE TEMP TABLE staging_import (
                artist_name text NOT NULL,
                track_name text NOT NULL,
                album_name text,
                timestamp_unix integer NOT NULL,
                mbid text
            );'''
            cur.execute(sql1)

            with cur.copy('''COPY staging_import(artist_name, track_name, album_name, timestamp_unix, mbid) FROM STDIN''') as copy:
                with connect_lastfm() as lastfm:
                    for listen in export_scrobbles(lastfm=lastfm):
                        r = listen.to_record()
                        copy.write_row((
                            r['artist_name'],      # placeholder keys
                            r['track_name'],
                            r['album_name'],
                            r['timestamp_unix'],   # must be Unix seconds as an integer
                            r['mbid'],
                        ))

            sql3 = '''
            INSERT INTO history (user_id, track_id, played_when, listened_ms)
            SELECT 
                1, --placeholder for user_id
                s.track_id,
                to_timestamp(i.timestamp_unix), -- Converts Unix seconds to TIMESTAMPTZ
                s.duration_ms
            FROM staging_import i
            JOIN songs s
                ON i.track_name = s.track_name
                AND i.artist_name = s.artist_name
            ON CONFLICT (user_id, track_id, played_when) DO NOTHING;
            ;
            '''
            cur.execute(sql3)

            sql4 = '''DROP TABLE staging_import;'''
            cur.execute(sql4)

        conn.commit()
        conn.close()

connect_lastfm()
import_user_data()