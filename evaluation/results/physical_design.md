# History index experiment

PostgreSQL 16.14, 17,509 listening events, one active listener (341173). Each query used 3 warmups and 15 timed executions per configuration. Times cover query execution and fetching all rows with a warm local database cache. Streamlit caching is excluded.

Measured at 2026-12-04T20:12:40.130996+00:00.

| Configuration | Dashboard ms | History ms | Genre recommendations ms | Audio similarity ms | Added index bytes |
|---|---:|---:|---:|---:|---:|
| baseline | 3.815 | 5.383 | 38.933 | 72.556 | 0 |
| user_date | 2.539 | 4.219 | 36.443 | 76.726 | 729,088 |
| user_track_date | 2.619 | 4.270 | 35.991 | 70.489 | 1,064,960 |
| both | 2.534 | 4.517 | 35.641 | 68.494 | 1,794,048 |

Timing spread (first and third quartiles of client elapsed time):

| Configuration | Query | Q1 ms | Median ms | Q3 ms |
|---|---|---:|---:|---:|
| baseline | Dashboard | 3.690 | 3.815 | 3.991 |
| baseline | History | 5.320 | 5.383 | 5.627 |
| baseline | Genre recommendations | 37.864 | 38.933 | 39.812 |
| baseline | Audio similarity | 70.673 | 72.556 | 74.084 |
| user_date | Dashboard | 2.486 | 2.539 | 2.585 |
| user_date | History | 4.180 | 4.219 | 4.330 |
| user_date | Genre recommendations | 36.043 | 36.443 | 36.577 |
| user_date | Audio similarity | 72.993 | 76.726 | 90.117 |
| user_track_date | Dashboard | 2.494 | 2.619 | 2.710 |
| user_track_date | History | 4.234 | 4.270 | 4.350 |
| user_track_date | Genre recommendations | 34.468 | 35.991 | 37.365 |
| user_track_date | Audio similarity | 66.926 | 70.489 | 76.801 |
| both | Dashboard | 2.506 | 2.534 | 2.573 |
| both | History | 4.409 | 4.517 | 4.730 |
| both | Genre recommendations | 34.979 | 35.641 | 38.123 |
| both | Audio similarity | 66.822 | 68.494 | 69.488 |

History access in the listening-history query plans:

```text
baseline:
  Seq Scan : rows=297, filtered=17212
  Sorting: Sort
user_date:
  Bitmap Heap Scan : rows=297, filtered=0
  Bitmap Index Scan history_user_played_idx: rows=297, filtered=0
  Sorting: Sort
```

History heap: 2,097,152 bytes. All configurations returned identical results. The indexes were rolled back. None were deployed. Small timing differences may be noise. Compare individual indexes before choosing both, and check the plans to see whether sorting is still needed.

The JSON contains full EXPLAIN (ANALYZE, BUFFERS) plans, timings, SQL, parameters, settings, and index sizes. This experiment uses one listener and date range, with configurations tested in a fixed order. It does not measure concurrent use, network latency, insert cost, or statistical significance.

Reproduce on a fresh local rebuild:

```bash
python -m evaluation.benchmark --database-url postgresql://localhost/music_benchmark --allow-index-changes
```
