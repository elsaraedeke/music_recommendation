# History index experiment

Measured November 22, 2026 at commit `63da6c2`, before popular songs were used to fill short genre lists. Rerun the benchmark before citing these timings for the current recommendation query.

PostgreSQL 16.14, 17,509 listening events, one active listener (341173). Each query used 3 warmups and 15 timed executions per configuration. Times cover query execution and fetching all rows with a warm local database cache. Streamlit caching is excluded.

| Configuration | Dashboard ms | History ms | Genre recommendations ms | Added index bytes |
|---|---:|---:|---:|---:|
| baseline | 3.335 | 5.109 | 38.435 | 0 |
| user_date | 2.485 | 4.147 | 36.310 | 729,088 |
| user_track_date | 2.508 | 4.144 | 36.566 | 1,064,960 |
| both | 2.490 | 4.254 | 36.356 | 1,794,048 |

History access in the query plans:

```text
baseline:
  Seq Scan : rows=297, filtered=17212
user_date:
  Bitmap Heap Scan : rows=297, filtered=0
  Bitmap Index Scan history_user_played_idx: rows=297, filtered=0
```

History heap: 1,572,864 bytes. All configurations returned identical results. The indexes were rolled back. None were deployed. Small timing differences may be noise. Compare individual indexes before choosing both, and check the plans to see whether sorting is still needed.

The JSON contains full EXPLAIN (ANALYZE, BUFFERS) plans, timings, SQL, parameters, settings, and index sizes. This experiment uses one listener and date range, with configurations tested in a fixed order. It does not measure concurrent use, network latency, insert cost, or statistical significance.

Reproduce on a fresh local rebuild:

```bash
python -m evaluation.benchmark --database-url postgresql://localhost/music_benchmark --allow-index-changes
```

The user/date index reduced dashboard and history medians by about 25.5% and 18.8%, using 729,088 bytes. Both indexes together gave no further median benefit and used 1,794,048 bytes, more than the 1,572,864-byte history table. History results still required sorting. These results do not establish which indexes to deploy.
