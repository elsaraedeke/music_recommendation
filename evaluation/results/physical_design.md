# History index experiment

PostgreSQL 18.6, 17,509 listening events, one active listener (341173). Each query used 3 warmups and 15 timed executions per configuration. Times cover query execution and fetching all rows with a warm local database cache. Streamlit caching is excluded.

Measured at 2026-12-05T00:17:50.341719+00:00.

| Configuration | Dashboard ms | History ms | Genre recommendations ms | Audio similarity ms | Added index bytes |
|---|---:|---:|---:|---:|---:|
| baseline | 3.828 | 5.374 | 43.771 | 75.544 | 0 |
| user_date | 3.088 | 4.619 | 42.356 | 74.664 | 729,088 |
| user_track_date | 3.055 | 4.605 | 42.128 | 73.626 | 1,064,960 |
| both | 3.220 | 4.871 | 42.390 | 74.475 | 1,794,048 |

Timing spread (first and third quartiles of client elapsed time):

| Configuration | Query | Q1 ms | Median ms | Q3 ms |
|---|---|---:|---:|---:|
| baseline | Dashboard | 3.689 | 3.828 | 3.933 |
| baseline | History | 5.265 | 5.374 | 5.665 |
| baseline | Genre recommendations | 43.575 | 43.771 | 44.405 |
| baseline | Audio similarity | 75.191 | 75.544 | 76.664 |
| user_date | Dashboard | 3.000 | 3.088 | 3.241 |
| user_date | History | 4.553 | 4.619 | 4.901 |
| user_date | Genre recommendations | 41.131 | 42.356 | 42.631 |
| user_date | Audio similarity | 73.868 | 74.664 | 74.961 |
| user_track_date | Dashboard | 2.913 | 3.055 | 3.256 |
| user_track_date | History | 4.430 | 4.605 | 4.978 |
| user_track_date | Genre recommendations | 41.748 | 42.128 | 42.433 |
| user_track_date | Audio similarity | 73.261 | 73.626 | 75.069 |
| both | Dashboard | 2.951 | 3.220 | 3.320 |
| both | History | 4.522 | 4.871 | 5.085 |
| both | Genre recommendations | 41.630 | 42.390 | 42.757 |
| both | Audio similarity | 74.119 | 74.475 | 75.580 |

History access in the listening-history query plans:

```text
baseline:
  Seq Scan : rows=297.0, filtered=17212
  Sorting: Sort
user_date:
  Bitmap Heap Scan : rows=297.0, filtered=0
  Bitmap Index Scan history_user_played_idx: rows=297.0, filtered=0
  Sorting: Sort
```

History heap: 2,097,152 bytes. All configurations returned identical results. The indexes were rolled back. None were deployed. Small timing differences may be noise. Compare individual indexes before choosing both, and check the plans to see whether sorting is still needed.

The JSON contains full EXPLAIN (ANALYZE, BUFFERS) plans, timings, SQL, parameters, settings, and index sizes. This experiment uses one listener and date range, with configurations tested in a fixed order. It does not measure concurrent use, network latency, insert cost, or statistical significance.

Reproduce on a fresh local rebuild:

```bash
python -m evaluation.benchmark --database-url postgresql://localhost/music_benchmark --allow-index-changes
```
