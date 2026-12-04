# History index experiment

PostgreSQL 18.6, 17,509 listening events, one active listener (341173). Each query used 3 warmups and 15 timed executions per configuration. Times cover query execution and fetching all rows with a warm local database cache. Streamlit caching is excluded.

Measured at 2026-12-04T23:00:22.630065+00:00.

| Configuration | Dashboard ms | History ms | Genre recommendations ms | Audio similarity ms | Added index bytes |
|---|---:|---:|---:|---:|---:|
| baseline | 3.788 | 4.876 | 40.218 | 93.432 | 0 |
| user_date | 2.702 | 4.266 | 41.684 | 97.272 | 729,088 |
| user_track_date | 3.045 | 4.549 | 42.772 | 96.783 | 1,064,960 |
| both | 2.672 | 4.442 | 41.330 | 96.688 | 1,794,048 |

Timing spread (first and third quartiles of client elapsed time):

| Configuration | Query | Q1 ms | Median ms | Q3 ms |
|---|---|---:|---:|---:|
| baseline | Dashboard | 3.506 | 3.788 | 3.984 |
| baseline | History | 4.800 | 4.876 | 5.012 |
| baseline | Genre recommendations | 40.157 | 40.218 | 41.895 |
| baseline | Audio similarity | 91.411 | 93.432 | 96.657 |
| user_date | Dashboard | 2.639 | 2.702 | 2.736 |
| user_date | History | 4.162 | 4.266 | 4.383 |
| user_date | Genre recommendations | 38.680 | 41.684 | 42.872 |
| user_date | Audio similarity | 94.575 | 97.272 | 98.142 |
| user_track_date | Dashboard | 2.895 | 3.045 | 3.166 |
| user_track_date | History | 4.407 | 4.549 | 4.663 |
| user_track_date | Genre recommendations | 40.469 | 42.772 | 44.855 |
| user_track_date | Audio similarity | 95.500 | 96.783 | 98.137 |
| both | Dashboard | 2.624 | 2.672 | 3.104 |
| both | History | 4.421 | 4.442 | 4.859 |
| both | Genre recommendations | 40.495 | 41.330 | 42.560 |
| both | Audio similarity | 93.913 | 96.688 | 97.754 |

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

History heap: 1,630,208 bytes. All configurations returned identical results. The indexes were rolled back. None were deployed. Small timing differences may be noise. Compare individual indexes before choosing both, and check the plans to see whether sorting is still needed.

The JSON contains full EXPLAIN (ANALYZE, BUFFERS) plans, timings, SQL, parameters, settings, and index sizes. This experiment uses one listener and date range, with configurations tested in a fixed order. It does not measure concurrent use, network latency, insert cost, or statistical significance.

Reproduce on a fresh local rebuild:

```bash
python -m evaluation.benchmark --database-url postgresql://localhost/music_benchmark --allow-index-changes
```
