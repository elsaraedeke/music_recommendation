# Music Recommendations and Listening History

A Streamlit app for listening statistics, recommendations, and likes, using PostgreSQL and synthetic listeners.

## Install

Use Python 3.10+ and PostgreSQL 16+. Run these commands from the project folder:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp -n .env.example .env
```

Set `DATABASE_URL` in `.env` to your Neon connection URL. Keep credentials out of Git.
If you use the shared database, skip the next section.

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

If setup rejects the original recommendation method constraint, run this in pgAdmin as the table owner.
On shared Neon, run `SET ROLE project_developers;` first and `RESET ROLE;` afterward.

```sql
BEGIN;
ALTER TABLE public.recommendation_runs
    DROP CONSTRAINT IF EXISTS recommendation_runs_method_check;
ALTER TABLE public.recommendation_runs
    ADD CONSTRAINT recommendation_runs_method_check
    CHECK (method IN ('popularity_v1', 'genre_v1', 'genre_v2'));
COMMIT;
```

This keeps saved lists and allows the current genre method. It can be run again safely.
Renamed or additional method constraints must also allow these versions.
Pulling Git changes does not update database tables.
