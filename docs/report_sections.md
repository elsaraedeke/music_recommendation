# Physical Design and Evaluation Report Sections

These sections describe the December 4, 2026 local measurements of the current implementation. They replace the earlier physical design results and include audio similarity in both performance and recommendation quality evaluation. Full evidence is stored in [physical_design.json](../evaluation/results/physical_design.json) and [recommendation_quality.json](../evaluation/results/recommendation_quality.json).

## 5 Physical Design

### Workload and baseline

Our physical design targets four representative application queries: dashboard totals, ordered listening history, genre recommendations, and audio similarity recommendations. Dashboard and history queries filter by one user and a date range. Recommendation queries build a user profile from activity before a cutoff, exclude previously heard tracks, and rank candidates. Both recommendation workloads reuse the application's current SQL through `candidate_query`, so the experiment measures the implemented recommendation methods.

The baseline already contains primary key indexes, unique constraint indexes, and the partial unique index `history_lastfm_event_key`. The partial index on `(user_id, track_id, played_when)` applies only to `source = 'lastfm'` and prevents duplicate imported events. It does not cover ordinary synthetic/local listening events. Therefore, baseline means no additional experimental performance indexes, rather than a database without indexes.

We compared these B-tree configurations:

| Configuration | Additional history index columns | Added storage |
|---|---|---:|
| Baseline | None | 0 KiB |
| User/date | `(user_id, played_when DESC, history_id DESC)` | 712 KiB |
| User/track/date | `(user_id, track_id, played_when)` | 1,040 KiB |
| Both | Both candidate indexes | 1,752 KiB |

The user/date index places the equality predicate first, followed by the timestamp used for range filtering. The final history ID provides deterministic ordering when events share a timestamp. Although its key order matches the history ordering, joins and the chosen access path can still require sorting. The user/track/date candidate supports predicates involving a user and track, including exclusion of heard tracks, but its timestamp is behind an unconstrained track column for user/date-only filtering.

### Selected index and deployment

We selected the user/date index as a compact optimization for dashboard and history queries:

```sql
CREATE INDEX IF NOT EXISTS history_user_played_idx
ON public.history (user_id, played_when DESC, history_id DESC);
```

Compared with baseline, its dashboard median decreased from 3.815 to 2.539 ms, a 33.5% reduction, and its history median decreased from 5.383 to 4.219 ms, a 21.6% reduction. It added 729,088 bytes. The alternative single index used 335,872 more bytes and had slightly higher dashboard and history medians in this run. Using both indexes added 1,794,048 bytes; it offered little additional dashboard benefit and a higher history median than user/date alone.

This choice prioritizes dashboard and history response time. Genre recommendations decreased from 38.933 to 36.443 ms with user/date, while audio similarity increased from 72.556 to 76.726 ms. Both indexes produced the lowest recommendation medians in this experiment, so user/date is not a universal latency winner. The small sample and fixed configuration order do not establish statistical significance or a globally optimal physical design. Insert cost was not measured.

The deployment SQL lives in `database/indexes.sql`, separately from the baseline `database/schema.sql`. Fresh benchmark databases omit the optional index. The benchmark creates candidate indexes inside savepoints, rolls back each configuration, verifies matching result hashes, and confirms that neither candidate remains afterward. It rejects a database where a candidate index already exists. We validated the deployment script twice on a separate local copy and confirmed identical results for all four workloads. Applying it to a shared application database remains a separate deployment step.

### Query plan evidence

For listener 341173 and the May–October history window, the baseline history plan sequentially scanned the history relation, returned 297 rows, and removed 17,212 rows by filtering. With user/date, PostgreSQL used a bitmap index scan on `history_user_played_idx` followed by a bitmap heap scan to retrieve the same 297 matching rows. A Sort node remained in both plans.

```mermaid
flowchart LR
    A[Baseline history sequential scan] --> B[297 matches and 17212 rows filtered]
    B --> C[Joins and Sort]
    D[User date bitmap index scan] --> E[Bitmap heap scan of 297 matches]
    E --> F[Joins and Sort]
```

The saved `EXPLAIN (ANALYZE, BUFFERS)` plans also show that total shared-buffer hits at the history query's root fell from 1,592 to 1,344, with zero shared-buffer reads in both captured plans. These counters describe the full query, including joins. The plan's server execution time is a separate measurement from the client medians reported below.

## 7 Evaluation

### 7.1 Query performance

We asked whether the candidate indexes improve representative application queries enough to justify their storage overhead while preserving results. The experiment ran on a disposable local PostgreSQL 16.14 database with Python 3.14.6 on macOS arm64. It contained 28,352 songs, 28,352 audio-feature rows, 10,692 artists, 22,543 albums, 6 genres, 30,380 song–genre links, 100 synthetic users, 17,509 listening events, and 729 likes. PostgreSQL used 4 MB `work_mem`, 128 MB `shared_buffers`, and JIT enabled; the JSON records the remaining measured settings.

The benchmark selected the listener with the most history, breaking ties by user ID; this was user 341173. Dashboard and history used the half-open UTC interval `[2026-05-01, 2026-11-01)`. Recommendations used activity before `2026-09-01T00:00:00Z` and requested ten songs. Each query had three warmups and fifteen timed executions per configuration. Automatic prepared statements and Streamlit caching were excluded. Reported times are median client elapsed time for executing SQL and fetching all result rows, not exclusively PostgreSQL server execution time.

| Configuration | Dashboard ms | History ms | Genre recommendations ms | Audio similarity ms | Added index bytes |
|---|---:|---:|---:|---:|---:|
| Baseline | 3.815 | 5.383 | 38.933 | 72.556 | 0 |
| User/date | 2.539 | 4.219 | 36.443 | 76.726 | 729,088 |
| User/track/date | 2.619 | 4.270 | 35.991 | 70.489 | 1,064,960 |
| Both | 2.534 | 4.517 | 35.641 | 68.494 | 1,794,048 |

For user/date, the first-to-third-quartile interval was 2.486–2.585 ms for dashboard and 4.180–4.330 ms for history, compared with baseline intervals of 3.690–3.991 and 5.320–5.627 ms. Audio similarity showed greater spread: 72.993–90.117 ms with user/date, compared with 70.673–74.084 ms at baseline. All configurations returned identical result hashes for every workload. The JSON contains every sample, result count, full query plan, SQL fingerprint, parameter, and index size; the generated Markdown includes all quartiles.

These measurements support user/date for the tested dashboard/history workload. They do not measure concurrent requests, insert/update overhead, remote database latency, or UI rendering. Queries ran with a warm local cache, for one listener and date range, and configurations ran in a fixed order. Timing differences for recommendation workloads should be treated cautiously. More listeners, randomized configuration order, repeated independent trials, and write-cost measurements would strengthen deployment decisions.

### 7.2 Recommendation quality and coverage

We compared four methods: catalog popularity, the original duration-weighted genre method, the current genre method, and audio similarity. The current genre method weights partial listens by completion, splits evidence across a song's genres, and fills short lists with popular unheard tracks. Audio similarity uses a favorite genre and three consistent normalized audio features, with genre and popularity fallbacks. The evaluation tests the combined implementations; it does not isolate the contribution of each algorithm change.

Validation used history before July 1, 2026 and future activity during July–August. Test used history before September 1 and future activity during September–October. A relevant target was an unheard song played to at least 80% completion within the evaluation window. Prior history excluded a song even if its listening duration was unknown. Observed listening duration was clamped at the window boundary to avoid using activity after that boundary.

Precision@10 is hits divided by ten, including when a list is short. Recall@10 is hits divided by the user's number of distinct relevant targets. Binary NDCG@10 discounts hits at lower ranks and divides by the ideal ranking's discounted gain. Quality metrics are averaged equally across users with at least one relevant target: 92 users in validation and 93 in test. Coverage and list completeness include all 100 users. Catalog coverage is the number of distinct recommended tracks divided by all 28,352 catalog tracks.

Validation results:

| Method | Precision@10 | Recall@10 | NDCG@10 |
|---|---:|---:|---:|
| Popularity | 0.2174% | 0.0516% | 0.2362% |
| Original genre | 0.6522% | 0.1295% | 0.7126% |
| Current genre | 0.7609% | 0.1553% | 0.8051% |
| Audio similarity | 0.8696% | 0.2369% | 0.7180% |

Test results:

| Method | Precision@10 | Recall@10 | NDCG@10 | Distinct tracks | Catalog coverage | Mean query ms |
|---|---:|---:|---:|---:|---:|---:|
| Popularity | 0.2151% | 0.0765% | 0.2203% | 11 | 0.0388% | 9.69 |
| Original genre | 0.2151% | 0.0645% | 0.2203% | 76 | 0.2681% | 34.35 |
| Current genre | 0.2151% | 0.0645% | 0.2203% | 76 | 0.2681% | 38.56 |
| Audio similarity | 0.2151% | 0.0556% | 0.2512% | 803 | 2.8323% | 65.18 |

All methods returned ten recommendations for every user in both windows. Although personalized methods had higher validation precision, all four methods had the same test precision and only two total exact-song hits each. The evidence therefore does not establish improved test accuracy. Audio similarity recommended 803 distinct tracks, 73 times popularity's 11 tracks, at a higher query cost. This demonstrates broader coverage across users; it does not establish greater within-list diversity or user satisfaction.

Recommendation quality was evaluated read-only on the baseline database without the optional performance index. Its latency figures are means across user requests, whereas Section 7.1 reports repeated medians for one active listener. The two timing tables answer different questions and should not be compared as equivalent measurements.

The dataset contains synthetic listeners and very few exact-song hits. The generator repeats randomly selected favorites, but discovery evaluation excludes previously heard favorites. Catalog popularity comes from one snapshot, audio normalization uses fixed scales, and the test period was inspected during development. No cold-start user had relevant validation targets; only one did in test. These constraints limit conclusions about generalization, cold-start quality, statistical significance, and real-user satisfaction.

### 7.3 Database correctness

The final automated run passed all 83 tests, including database tests on an empty local database. Tests cover fractional listening minutes, user/date boundaries, genre attribution, cutoff behavior, audio ranking and fallbacks, Last.fm deduplication, integrity constraints, and failure rollback.

The `check_listen_duration` trigger rejects a known listening duration longer than its song. The `check_song_duration` trigger rejects shortening a song below an existing known listen. The implementation locks song rows during validation and restricts duration decreases to READ COMMITTED-compatible isolation; tests verify rejection under REPEATABLE READ and SERIALIZABLE. These tests cover specified cases rather than a concurrent stress workload.

Recommendation saving inserts a run and its ranked items within one transaction. `test_item_failure_rolls_back_whole_run_and_preserves_earlier_run` confirms that a failing item insert removes the new run and its items while preserving an earlier run. Pipeline tests also verify that invalid listens, foreign-key failures, and failed complete setup roll back earlier writes. Catalog loading uses staging tables and commits only after checking source consistency and references. These checks provide evidence for atomicity and preservation of prior data.

Reproduction commands, after loading clean data and starting local PostgreSQL:

```bash
createdb music_benchmark
python setup_database.py --database-url postgresql://localhost/music_benchmark
python -m evaluation.benchmark --database-url postgresql://localhost/music_benchmark --allow-index-changes
python -m evaluation.recommendations --database-url postgresql://localhost/music_benchmark
createdb music_pipeline_test
TEST_DATABASE_URL=postgresql://localhost/music_pipeline_test python -m unittest discover -s tests -v
```

Use fresh disposable databases for these commands. Install `database/indexes.sql` on the application database separately, as documented in the README.

## Submission integration

The report responsibilities supplied by the team are Elsa for application context and data pipeline, Siri for database design and query workload, Monica for physical design and evaluation, and Ha for the modern data component and implementation. Lessons learned and contributions are shared. These assignments describe report responsibilities; the team should identify each member's actual technical contributions in Section 10.

For the design section, distinguish track performer from the derived representative album artist: 382 tracks have a different artist ID from their album. The normalizer chooses the most common performer among distinct album tracks, with alphabetical tie-breaking; it does not verify an original album credit. Do not claim `album_id → songs.artist_id`. Explain that `songs.genre_id` stores a primary playlist genre while `song_genres` preserves all genre labels. Normalization and loading validate that each primary pair appears in the bridge.

The original report and rubric files were not included with this request. Integrate these sections into the team's report and check the final numbering. Remaining team-supplied items include the original dataset source and license, an ER diagram and NL-to-RA-to-SQL example, GUI screenshots, actual technical contributions, and a complete AI-use disclosure. The repository is [elsaraedeke/music_recommendation](https://github.com/elsaraedeke/music_recommendation).

For this revision, OpenAI Codex assisted with benchmark changes, performance-index SQL, representative query corrections, automated checks, and drafting these report sections. Supplement that statement with the team's other AI use before submission.
