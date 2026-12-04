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

Apply the selected performance index to the application database after setup:

```bash
psql "postgresql://localhost/music_recommendation" -X -v ON_ERROR_STOP=1 -1 -f database/indexes.sql
```

[indexes.sql](database/indexes.sql) adds `(user_id, played_when DESC, history_id DESC)`
on listening history and can be applied again safely. The December 4 experiment supports
this choice for dashboard and history filtering with 712 KiB of additional index storage.
Audio similarity was slower with this index in that run; see the measured tradeoffs in
[physical_design.md](evaluation/results/physical_design.md).
`schema.sql` keeps only the baseline constraints and integrity indexes, so setup does
not automatically install the optional performance index.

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
The suite covers user/date filtering, fractional listening minutes, recommendation cutoffs,
audio ranking, trigger rejection, failed-import rollback, and atomic saving of recommendation lists.

## Run evaluation

Test candidate indexes on a separate local database. Do not apply `database/indexes.sql`
to this database; the benchmark refuses to run if either candidate index already exists:

```bash
createdb music_benchmark
python setup_database.py --database-url "postgresql://localhost/music_benchmark"
python -m evaluation.benchmark --database-url "postgresql://localhost/music_benchmark" --allow-index-changes
```

Measure recommendation quality on that same baseline database containing the synthetic listeners:

```bash
python -m evaluation.recommendations --database-url "postgresql://localhost/music_benchmark"
```

The physical design experiment compares baseline, user/date, user/track/date, and both
indexes for dashboard totals, listening history, current genre recommendations, and audio
similarity. Recommendation SQL is shared with the application. Each query uses three warmups
and 15 timed executions; timings include execution and fetching all rows. The JSON records
individual timings, quartiles, full `EXPLAIN (ANALYZE, BUFFERS)` plans, SQL fingerprints,
parameters, database settings, and index sizes. Result hashes must agree across configurations.
Candidate indexes are rolled back and verified absent after the experiment.

Quality evaluation compares popularity, original genre, current genre, and audio methods
using July–August validation and September–October test windows. It reports precision,
recall, NDCG, catalog coverage, list completeness, and query latency. It runs read-only.

Results are saved in
[recommendation_quality.md](evaluation/results/recommendation_quality.md),
[physical_design.md](evaluation/results/physical_design.md), and their matching JSON files.
Copy-ready Physical Design and Evaluation sections are in
[report_sections.md](docs/report_sections.md).

Run the seven representative user-specific SQL examples with their default listener/date range:

```bash
psql "postgresql://localhost/music_benchmark" -X -v ON_ERROR_STOP=1 -f queries/return_data.sql
```

The file documents optional session settings for choosing another listener, date range, or track.

## Update an existing database

Run once as the table owner to add audio features, Last.fm imports, and the new recommendation methods:

```bash
python setup_database.py --upgrade --skip-seed
```

On shared Neon, add `--role project_developers` if your teammate role is a member of that group.
The update adds missing audio features for existing songs from `data/cleaned_data/spotify_cleaned.csv`.
It keeps catalog edits, existing audio features, listeners, history, likes, and saved lists. It does not reload the catalog or generate demo data.
It can be run again safely. Pulling Git changes does not update database tables.
