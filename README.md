# Music Recommendations and Listening History

A Streamlit app for listening statistics, recommendations, and likes, using PostgreSQL, demo listeners, and public Last.fm history.

## Install

Use Python 3.10+ and PostgreSQL 16+. Run these commands from the project folder:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp -n .env.example .env
```

Set `DATABASE_URL` in `.env` to your Neon connection URL. Keep credentials out of Git.
If you use uv, `uv sync --locked` installs the same app dependencies.
For an existing database, follow **Update an existing database** instead of building a new one.

## Build a local database

Start your local PostgreSQL server, then create a database:

```bash
createdb music_recommendation
```

Set `.env` to:

```text
DATABASE_URL="postgresql://localhost/music_recommendation"
```

Prepare the data and load the database:

```bash
python cleaning_scripts/cleaned_spotify.py
python cleaning_scripts/normalize_spotify.py
python setup_database.py
```

This loads 28,352 songs, 100 listeners, 17,509 plays, and 729 likes.
Repeating setup adds no duplicates. Conflicting data stops the import and rolls it back.
An exported `DATABASE_URL` overrides `.env`. Use `--database-url URL` to select the setup target explicitly.

## Run the app

```bash
source .venv/bin/activate
python check_connection.py
python -m streamlit run app.py
```

Choose a listener, view **Listening**, or open **Discover** and click **Find songs**.
Hearts save or remove songs in **Likes**. Lists and likes save automatically.
Use **Refresh** to reload data immediately. Cached statistics expire after 60 seconds.

Dates use UTC and include both selected days. Plays include partial listens.
Genres come from playlist labels. Likes do not affect recommendations.

**Audio similarity** uses your favorite genre and three consistent audio traits from your history.
**Genre preferences** uses listening patterns. **Popularity** uses catalog scores.
New listeners get popular picks. Songs heard before the list's cutoff are excluded.

## Import Last.fm history

Create a [Last.fm API key](https://www.last.fm/api/account/create) and add it to `.env`:

```text
LASTFM_API_KEY="your_key"
```

The key owner needs an active Last.fm Pro subscription to read history under the
[current API policy](https://support.last.fm/t/api-keys-will-require-pro-from-1st-december/121030).
Restart the app, open **Import Last.fm**, and enter a public username.

Or import from the terminal:

```bash
python import_csv.py YOUR_LASTFM_USERNAME
```

Each import checks up to 1,000 recent scrobbles and saves unambiguous artist and song matches in our catalog.
Repeating an import adds no duplicates. Unmatched songs are reported and skipped.
Last.fm does not provide listening duration. Imported plays count toward recommendations and play totals,
but not listening minutes or completion percentages. Imported profiles are shared demo listeners, not private accounts.

## Run tests

Use an empty local database whose name ends in `_test`:

```bash
createdb music_pipeline_test
TEST_DATABASE_URL="postgresql://localhost/music_pipeline_test" python -m unittest discover -s tests -v
```

Tests roll back database changes. Without `TEST_DATABASE_URL`, database tests are skipped.

## Run evaluation

Measure recommendation quality on the local database:

```bash
python -m evaluation.recommendations --database-url "postgresql://localhost/music_recommendation"
```

Test candidate indexes on a separate local database:

```bash
createdb music_benchmark
python setup_database.py --database-url "postgresql://localhost/music_benchmark"
python -m evaluation.benchmark --database-url "postgresql://localhost/music_benchmark" --allow-index-changes
```

Candidate indexes are rolled back. Results are saved in
[recommendation_quality.md](evaluation/results/recommendation_quality.md),
[physical_design.md](evaluation/results/physical_design.md), and their matching JSON files.

## Update an existing database

Run once as the table owner to add audio features, Last.fm imports, and the new recommendation methods:

```bash
python setup_database.py --upgrade --skip-seed
```

On shared Neon, add `--role project_developers` if your teammate role is a member of that group.
The update adds missing audio features for existing songs from `data/cleaned_data/spotify_cleaned.csv`.
It keeps catalog edits, existing audio features, listeners, history, likes, and saved lists. It does not reload the catalog or generate demo data.
It can be run again safely. Pulling Git changes does not update database tables.
