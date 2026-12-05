# Music Recommendations and Listening History

A Streamlit app for listening stats, song recommendations, and likes. Use demo listeners or import public Last.fm history.

## Install

Use Python 3.10 or newer. Run this once, skipping the first two commands if you already have the repo open:

```bash
git clone https://github.com/elsaraedeke/music_recommendation.git
cd music_recommendation
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp -n .env.example .env
```

## Run with the shared database

Set `DATABASE_URL` in `.env` to the team's Neon connection URL. Then run:

```bash
source .venv/bin/activate
python check_connection.py
python -m streamlit run app.py
```

Choose a listener to see their activity, find songs, or manage likes.

Audio similarity uses the [original app query](queries/audio_candidate.sql) (`audio_v1`). It prioritizes the listener's favorite genre and compares songs using three consistent audio traits. The profile weights listens by completion and scales loudness and tempo. Genre preferences and popularity fill remaining places.

### Update an existing database

Run this as the table owner when an existing database needs schema updates:

```bash
python setup_database.py --upgrade --role project_developers
```

Omit `--role project_developers` if you connect as the owner directly. The update keeps existing data, including earlier recommendation lists, and fills missing audio features, key, and mode from the included catalog. Pulling Git changes does not update PostgreSQL.

## Run with a new local database

Start PostgreSQL 16 or newer. These commands use a local database role matching your computer username. Make sure `createdb` and `psql` are on your PATH.

```bash
source .venv/bin/activate
export DATABASE_URL="postgresql://localhost/music_recommendation"
createdb -h localhost music_recommendation
python setup_database.py
psql "$DATABASE_URL" -X -v ON_ERROR_STOP=1 -1 -f database/indexes.sql
python -m streamlit run app.py
```

The catalog and demo data are included. To use this database in a new terminal, set the same `DATABASE_URL` in `.env`. An exported URL takes priority over `.env`.

## Import Last.fm history

Create a [Last.fm API key](https://www.last.fm/api/account/create), add `LASTFM_API_KEY="your_key"` to `.env`, restart the app, and open **Import Last.fm**. You can also run:

```bash
python lastfm.py YOUR_LASTFM_USERNAME
```

An import checks up to 1,000 recent plays and saves songs with one matching artist and title in our catalog. Repeated imports add no duplicates. Imported profiles are visible to everyone using the demo. Last.fm does not provide listening duration, so these plays have no listening minutes. If Last.fm returns error 33, the API key owner needs a Pro subscription.

## Tests and evaluation

Run tests with an empty local database whose name ends in `_test`:

```bash
createdb -h localhost music_pipeline_test
TEST_DATABASE_URL="postgresql://localhost/music_pipeline_test" python -m unittest discover -s tests -v
```

Database tests roll back their changes. Without `TEST_DATABASE_URL`, they are skipped.

Run evaluation on a separate local database. Leave out `database/indexes.sql` so the benchmark can compare indexes against the baseline:

```bash
createdb -h localhost music_benchmark
python setup_database.py --database-url "postgresql://localhost/music_benchmark"
python -m evaluation.benchmark --database-url "postgresql://localhost/music_benchmark" --allow-index-changes
python -m evaluation.recommendations --database-url "postgresql://localhost/music_benchmark"
```

Results are in [physical_design.md](evaluation/results/physical_design.md) and [recommendation_quality.md](evaluation/results/recommendation_quality.md). Their JSON files contain measurements, query plans, and recommendation results. The benchmark rolls back its trial indexes.

## Project files

- `app.py`, `db.py`, `lastfm.py`: dashboard, database connection, and Last.fm import.
- `setup_database.py`: create or update tables and load data.
- `database/`: schema and the selected performance index.
- `queries/`: recommendation SQL, saved lists, and analytical examples.
- `pipeline/`: catalog cleaning, normalization, and demo data generation.
- `data/`: original and cleaned CSVs.
- `tests/`, `evaluation/`, `docs/`: tests, experiments, results, and report sections.

To rebuild the included catalog CSVs from the original data:

```bash
python -m pipeline.clean_catalog
python -m pipeline.normalize_catalog
```
